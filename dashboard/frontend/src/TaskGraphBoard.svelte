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
    toFlow,
    type WaveGraph,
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
    selectedId = null,
  }: {
    graph: WaveGraph;
    onselect: (id: string) => void;
    selectedId?: string | null;
  } = $props();

  const nodeTypes: NodeTypes = { task: TaskFlowNode, decoration: BuildDecorationNode };
  const model = $derived(toFlow(graph));

  let nodes = $state.raw<Node[]>([]);
  let edges = $state.raw<Edge[]>([]);

  const fitViewOptions = { padding: 0.08, minZoom: 0.2, maxZoom: 1 };
  const decorationNodes = $derived<Node[]>(
    model.decorations.map((decoration) => ({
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
    })),
  );

  $effect(() => {
    const taskNodes = model.nodes.map((node) => ({
      id: node.id,
      type: "task",
      position: node.position,
      data: {
        label: node.label,
        status: node.status,
        details: node.details,
        inspected: selectedId === node.id,
        activate: onselect,
      },
      width: BUILD_NODE_W,
      height: node.height,
      initialWidth: BUILD_NODE_W,
      initialHeight: node.height,
      focusable: false,
      draggable: false,
      connectable: false,
      selectable: true,
    }));
    nodes = [...decorationNodes, ...taskNodes];
    edges = model.edges.map((edge) => {
      const accent = edge.source === selectedId || edge.target === selectedId;
      const color = accent ? "var(--build-info)" : "var(--build-edge)";
      return {
        ...edge,
        type: "smoothstep",
        markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color },
        style: `stroke: ${color}; stroke-width: ${accent ? 1.6 : 1.15}`,
        zIndex: accent ? 1 : 0,
      };
    });
  });
</script>

<div class="task-graph" data-task-graph>
  <div class="task-graph-board" data-build-canvas>
    <div class="task-graph-stage" style:--graph-height="{model.height}px">
      <SvelteFlow
        bind:nodes
        bind:edges
        {nodeTypes}
        class="task-graph-flow"
        fitView
        {fitViewOptions}
        minZoom={0.2}
        maxZoom={2}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        panOnDrag
        zoomOnScroll
        zoomOnPinch
        zoomOnDoubleClick={false}
        preventScrolling
        deleteKey={null}
        defaultMarkerColor={null}
        proOptions={{ hideAttribution: true }}
        disableKeyboardA11y
      >
        <KeepNodeVisible id={selectedId} />
        <Controls showLock={false} {fitViewOptions} position="bottom-right" aria-label="Graph view" />
      </SvelteFlow>
    </div>
  </div>
</div>

<style>
  .task-graph-board {
    position: relative;
    width: 100%;
    overflow: hidden;
  }

  .task-graph :global(.task-graph-flow) {
    --xy-background-color: transparent;
    --xy-edge-stroke: color-mix(in srgb, var(--ink) 55%, var(--line));
    --xy-edge-stroke-width: 1.5;
    --xy-controls-button-background-color: var(--panel);
    --xy-controls-button-background-color-hover: var(--sunken);
    --xy-controls-button-color: var(--ink);
    --xy-controls-button-color-hover: var(--ink);
    --xy-controls-button-border-color: var(--line);
    --xy-controls-box-shadow: none;
    width: 100%;
    background: transparent !important;
  }

  .task-graph :global(.task-graph-flow .svelte-flow__controls) {
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    margin: 4px;
  }

  .task-graph :global(.task-graph-flow .svelte-flow__pane.dragging),
  .task-graph :global(.task-graph-flow .svelte-flow__pane.dragging .graph-node) {
    cursor: grabbing;
  }

  .task-graph :global(.task-graph-flow .svelte-flow__node) {
    padding: 0;
    border: none;
    background: transparent;
    box-shadow: none;
  }

  .task-graph :global(.task-graph-flow .svelte-flow__node.selectable:focus),
  .task-graph :global(.task-graph-flow .svelte-flow__node.selectable:focus-visible) {
    outline: 2px solid var(--brand);
    outline-offset: -2px;
  }

  .task-graph {
    min-width: 0;
    padding: 6px;
  }

  .task-graph-stage {
    position: relative;
    height: clamp(420px, max(calc(var(--graph-height, 0px) + 120px), 62dvh), 920px);
  }

  @media (max-width: 37.5rem) {
    .task-graph-stage {
      height: 360px;
    }
  }

  .task-graph :global(.task-graph-flow) {
    height: 100%;
    font-family: var(--font-sans, ui-sans-serif, system-ui, sans-serif);
    font-variant-numeric: tabular-nums;
  }

  .task-graph :global(.svelte-flow__node-decoration) {
    pointer-events: none;
  }

  .task-graph :global(.svelte-flow__pane) {
    cursor: grab;
  }
</style>
