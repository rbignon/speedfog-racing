<script lang="ts">
  import type { WsParticipant } from "$lib/websocket";
  import { SKULL_PATH } from "$lib/components/SkullIcon.svelte";
  import ZoomableSvg from "./ZoomableSvg.svelte";
  import FollowViewport from "./FollowViewport.svelte";
  import LivePlayerDots from "./LivePlayerDots.svelte";
  import { parseDagGraph } from "./types";
  import { computeLayout, stretchToAspect } from "./layout";
  import {
    buildDirectedAdjacency,
    expandNodePath,
    gameplayValidBridge,
    buildPlayerWaypoints,
    computeSlot,
    canonicalEdgeKey,
  } from "./parallel";
  import type { DirectedAdjacency } from "./parallel";
  import {
    NODE_RADIUS,
    NODE_COLORS,
    BG_COLOR,
    EDGE_STROKE_WIDTH,
    EDGE_COLOR,
    LABEL_MAX_CHARS,
    LABEL_FONT_SIZE,
    LABEL_COLOR,
    LABEL_OFFSET_Y,
    PLAYER_COLORS,
    RACER_DOT_RADIUS,
    MARK_REFERENCE_WIDTH,
    FILL_MAX_ROW_STRETCH,
    PARALLEL_PATH_SPACING,
    MAX_PARALLEL,
  } from "./constants";
  import type { DagNode, PositionedNode, RoutedEdge, DagLayout } from "./types";
  import NodePopup from "./NodePopup.svelte";
  import LayerGapChart, { type ChartLine } from "./LayerGapChart.svelte";
  import LayerDetailPanel from "./LayerDetailPanel.svelte";
  import {
    buildLayerDetail,
    buildTimelines,
    computeFieldStats,
    computeKillStats,
    gapSeries,
    swapMarks,
    pickTimelines,
    selectionGaps,
    type RunnerTimeline,
  } from "$lib/layer-gaps";
  import {
    computeConnections,
    computePlayersAtNode,
    computeVisitors,
    parseExitTexts,
    parseEntranceTexts,
    parseNodeLayers,
  } from "./popupData";
  import type { NodePopupData } from "./popupData";
  import { relayNames, relayPathHistory, relaySharedZones } from "$lib/relay";

  interface Props {
    graphJson: Record<string, unknown>;
    participants: WsParticipant[];
    raceStatus?: string;
    transparent?: boolean;
    highlightIds?: Set<string>;
    focusNodeId?: string | null;
    anonymous?: boolean;
    showLiveDots?: boolean;
    /** Draw live runners as named tags instead of orbiting dots. Off by
     * default: see LivePlayerDots' own doc on the prop it forwards to. */
    playerTags?: boolean;
    /** With playerTags, put each runner's zone under their name (see
     * LivePlayerDots' `tagZones`), for a map whose node labels are off. */
    tagZones?: boolean;
    follow?: boolean;
    maxLayers?: number;
    fullPathOpacity?: boolean;
    labelFontSize?: number;
    /** Draw the zone names. Off for a strip too short to read them. */
    showLabels?: boolean;
    /** Where a zone name is cut. The default is the map's usual 15. */
    labelMaxChars?: number;
    /** Width over height of the box the map fills, for the follow viewport. */
    containerAspect?: number;
    /** Fill `containerAspect`'s box with the whole graph, which would
     * otherwise be a thin strip: its rows spread apart up to
     * FILL_MAX_ROW_STRETCH, the rest left as free bands above and below
     * where the player tags put their names. */
    fillContainer?: boolean;
    /** With `follow`: keep the runners' marks (tags, trails, death skulls)
     * the size they have in a MARK_REFERENCE_WIDTH-wide window however far
     * the viewport zooms out, and grow the nodes partway, so a map shown
     * whole in a fixed box stays readable. */
    keepMarkSize?: boolean;
    /** Viewer's participant id; highlights their row in the node popup. */
    myParticipantId?: string | null;
    /** Under the map, compare the highlighted runners layer by layer (gap
     * chart and layer detail) once two or more are highlighted. Off by
     * default so overlays and cast scenes never show it; ignored in follow
     * mode. */
    layerGaps?: boolean;
    /** On a relay race, mark each zone where two or more runners of a team
     * played, in the team's color, with the number of runners, and, in the
     * comparison (`layerGaps`), show the baton swaps on the gap chart's team
     * lines and who held the baton under each team row of the layer detail.
     * The names all three need are only computed while this is on. Off by
     * default. */
    relayHandoffs?: boolean;
    onzonecodex?: (
      nodeId: string,
      displayName: string,
      zones: string[],
    ) => void;
  }

  let {
    graphJson,
    participants,
    raceStatus,
    transparent = false,
    highlightIds,
    focusNodeId = null,
    anonymous = false,
    showLiveDots = false,
    playerTags = false,
    tagZones = false,
    follow = false,
    maxLayers = 5,
    fullPathOpacity = false,
    labelFontSize = LABEL_FONT_SIZE,
    showLabels = true,
    labelMaxChars = LABEL_MAX_CHARS,
    containerAspect = undefined,
    fillContainer = false,
    keepMarkSize = false,
    myParticipantId = null,
    layerGaps = false,
    relayHandoffs = false,
    onzonecodex,
  }: Props = $props();

  let hasHighlight = $derived(highlightIds != null && highlightIds.size > 0);

  // What the follow viewport shows, so player tags stay on screen.
  let followWindow = $state<
    { left: number; right: number; top: number; bottom: number } | undefined
  >();

  let graph = $derived(parseDagGraph(graphJson));

  // How much wider than the reference the follow window is: marks scale by
  // that much, nodes and the edges between them by its square root, enough
  // to stay visible without crowding a whole seed's worth of them. Never
  // below 1: zooming in leaves everything as drawn.
  let markScale = $derived(
    keepMarkSize && follow && followWindow
      ? Math.max(
          1,
          (followWindow.right - followWindow.left) / MARK_REFERENCE_WIDTH,
        )
      : 1,
  );
  let nodeScale = $derived(Math.sqrt(markScale));

  let layout: DagLayout = $derived.by(() => {
    const base = computeLayout(graph);
    return fillContainer && containerAspect
      ? stretchToAspect(base, containerAspect, FILL_MAX_ROW_STRETCH)
      : base;
  });

  // Build node ID lookup
  let nodeMap: Map<string, PositionedNode> = $derived.by(() => {
    const map = new Map<string, PositionedNode>();
    for (const node of layout.nodes) {
      map.set(node.id, node);
    }
    return map;
  });

  // Build edge lookup: "fromId->toId" -> RoutedEdge
  let edgeMap: Map<string, RoutedEdge> = $derived.by(() => {
    const map = new Map<string, RoutedEdge>();
    for (const edge of layout.edges) {
      map.set(`${edge.fromId}->${edge.toId}`, edge);
    }
    return map;
  });

  // Forward + reverse adjacency for gameplay-valid gap-filling.
  // Forward edges are always walkable; reverse edges are only walkable
  // between already-visited nodes (enforced by gameplayValidBridge).
  let adjacency: DirectedAdjacency = $derived(
    buildDirectedAdjacency(layout.edges),
  );

  // The participants the paths, trails and death marks, and the layer
  // comparison's timelines, are drawn from. Those only move when a runner's
  // zone history, current zone, color, name or status does, a non-playing
  // runner's IGT (a finish time), or the order (it assigns the parallel
  // slots): while none did, this hands back the previous array, so a live
  // IGT tick re-walks no path and rebuilds no timeline. Typed down to the
  // compared fields: reading another one from these participants means
  // comparing it too. igt_ms is only current for a non-playing runner.
  type PathInput = Pick<
    WsParticipant,
    | "id"
    | "zone_history"
    | "current_zone"
    | "color_index"
    | "twitch_display_name"
    | "twitch_username"
    | "status"
    | "igt_ms"
    // Only whether a row is a team (never reassigned on a live row), not its
    // members' fields: those are read through relayNameMap.
    | "relay_members"
  >;
  let pathSnapshot: PathInput[] = [];
  let pathParticipants: PathInput[] = $derived.by(() => {
    const prev = pathSnapshot;
    const unchanged =
      participants.length === prev.length &&
      participants.every((p, i) => {
        const q = prev[i];
        return (
          q.id === p.id &&
          q.zone_history === p.zone_history &&
          q.current_zone === p.current_zone &&
          q.color_index === p.color_index &&
          q.twitch_display_name === p.twitch_display_name &&
          q.twitch_username === p.twitch_username &&
          q.status === p.status &&
          (p.status === "playing" || q.igt_ms === p.igt_ms)
        );
      });
    if (unchanged) return prev;
    pathSnapshot = participants;
    return participants;
  });

  // Participant id to name over every team row's members, for the handoff
  // markers. The previous Map comes back while the id/name pairs are the same,
  // so a member's online, ready, zones or is_live change recomputes nothing
  // downstream. Costs a scan of the rows per tick, on a relay map only.
  let relayNameKey = "";
  let relayNameMapPrev = new Map<string, string>();
  let relayNameMap: Map<string, string> = $derived.by(() => {
    if (!relayHandoffs) return relayNameMapPrev;
    const members = participants.flatMap((p) => p.relay_members ?? []);
    const key = members.map((m) => `${m.participant_id}=${m.name}`).join("\n");
    if (key === relayNameKey) return relayNameMapPrev;
    relayNameKey = key;
    relayNameMapPrev = relayNames(members);
    return relayNameMapPrev;
  });

  // One marker per team per zone where two or more distinct runners played.
  // Moves only with a zone history (through pathParticipants) or the names.
  interface HandoffMark {
    key: string;
    nodeId: string;
    teamId: string;
    slot: number;
    color: string;
    count: number;
    runners: string;
  }
  let handoffMarks: HandoffMark[] = $derived.by(() => {
    if (!relayHandoffs) return [];
    const marks: HandoffMark[] = [];
    const slots = new Map<string, number>();
    for (const p of pathParticipants) {
      if (!p.relay_members) continue;
      const color = PLAYER_COLORS[p.color_index % PLAYER_COLORS.length];
      for (const z of relaySharedZones(p.zone_history, relayNameMap)) {
        const slot = slots.get(z.nodeId) ?? 0;
        slots.set(z.nodeId, slot + 1);
        marks.push({
          key: `${p.id}:${z.nodeId}`,
          nodeId: z.nodeId,
          teamId: p.id,
          slot,
          color,
          count: z.distinct,
          runners: z.runners.join(", "),
        });
      }
    }
    return marks;
  });

  let nodeLayers = $derived(parseNodeLayers(graphJson));

  // --- Layer comparison (gap chart and layer detail under the map) ---

  let compareActive = $derived(
    layerGaps && !follow && (highlightIds?.size ?? 0) >= 2,
  );
  let viewZoom = $state(1);
  let viewPanX = $state(0);
  let viewScale = $state(0);
  let viewOriginX = $state(0);
  // The depth the panel shows: the last hovered one (it stays when the
  // pointer leaves the chart), or the pinned one.
  let shownLayer = $state<number | null>(null);
  let pinnedLayer = $state<number | null>(null);
  // Boss columns show the time to the kill instead of the time on the depth.
  // The final boss is left out: its kill is the run's end.
  let bossKillMode = $state(true);
  // A layer kept across a seed change (a daily reroll) may point past the
  // new graph's last one: it shows nothing rather than an empty column.
  let activeLayer = $derived(
    shownLayer !== null && shownLayer < graph.totalLayers ? shownLayer : null,
  );
  // Each comparison starts with the panel hidden, until its first hover.
  $effect(() => {
    if (!compareActive) {
      shownLayer = null;
      pinnedLayer = null;
      bossKillMode = true;
    }
  });

  let timelines: Map<string, RunnerTimeline> = $derived(
    buildTimelines(pathParticipants, nodeLayers, graph.totalLayers),
  );
  let fieldStats = $derived(computeFieldStats(timelines.values()));
  let killNodes = $derived(
    new Set(
      graph.nodes
        .filter((n) => n.type === "boss_arena" || n.type === "major_boss")
        .map((n) => n.id),
    ),
  );
  // From the timelines only, never the ticking participants.
  let killStats = $derived(computeKillStats(timelines.values(), killNodes));
  let selectedTimelines = $derived(
    pickTimelines(timelines, highlightIds ?? []),
  );
  let selectionGapRows = $derived(
    selectionGaps(selectedTimelines, graph.totalLayers),
  );
  let runnerLooks = $derived(
    new Map(
      pathParticipants.map((p) => [
        p.id,
        {
          name: p.twitch_display_name || p.twitch_username,
          color: PLAYER_COLORS[p.color_index % PLAYER_COLORS.length],
          status: p.status,
        },
      ]),
    ),
  );
  // Timelines, looks and gaps all come from the same participants, so every
  // selected id has each of them.
  // A team row's baton swaps (relay races only; a solo row has none). Read
  // through pathParticipants and relayNameMap, so a tick recomputes nothing.
  let chartLines: ChartLine[] = $derived.by(() => {
    const rows = new Map(pathParticipants.map((p) => [p.id, p]));
    return [...selectedTimelines].map(([id, timeline]) => {
      const gaps = selectionGapRows.get(id)!;
      const row = rows.get(id);
      return {
        id,
        color: runnerLooks.get(id)!.color,
        name: runnerLooks.get(id)!.name,
        series: gapSeries(timeline, gaps),
        swaps: row?.relay_members
          ? swapMarks(timeline, gaps, relayNameMap)
          : undefined,
      };
    });
  });
  let layerXs = $derived(layout.layerX);
  // The only comparison input read on every tick: a playing runner's live
  // IGT, for its time so far on the shown layer.
  let detailColumns = $derived.by(() => {
    if (activeLayer === null) return [];
    // The live IGT only feeds a playing runner's row on its current depth:
    // with no such row shown (a finished race, a past depth), the panel
    // never reads the ticking participants.
    const live = new Set(
      [...selectedTimelines]
        .filter(
          ([, t]) => t.status === "playing" && t.deepestLayer === activeLayer,
        )
        .map(([id]) => id),
    );
    const liveIgt = new Map(
      live.size > 0
        ? participants
            .filter((p) => live.has(p.id))
            .map((p) => [p.id, p.igt_ms])
        : [],
    );
    return buildLayerDetail(
      activeLayer,
      [...selectedTimelines].map(([id, timeline]) => ({
        id,
        timeline,
        igtMs: liveIgt.get(id) ?? 0,
      })),
      selectionGapRows,
      fieldStats,
      bossKillMode ? killStats : null,
    );
  });
  let killSwitch = $derived(detailColumns.some((c) => killStats.has(c.nodeId)));

  // Per-participant visited set (node_ids seen in zone_history + current_zone).
  let visitedByParticipant: Map<string, Set<string>> = $derived.by(() => {
    const map = new Map<string, Set<string>>();
    for (const p of pathParticipants) {
      const set = new Set<string>();
      if (p.zone_history) {
        for (const entry of p.zone_history) set.add(entry.node_id);
      }
      if (p.current_zone) set.add(p.current_zone);
      map.set(p.id, set);
    }
    return map;
  });

  // Compute player path polylines with parallel offset on shared edges
  interface PlayerPath {
    id: string;
    color: string;
    displayName: string;
    segments: string[];
    finalNodeId: string;
    finalX: number;
    finalY: number;
  }

  let playerPaths: PlayerPath[] = $derived.by(() => {
    // Step 1: Deduplicate and expand node paths for each participant
    const expandedMap = new Map<string, string[]>();

    for (const p of pathParticipants) {
      if (!p.zone_history || p.zone_history.length === 0) continue;

      const deduped: string[] = [];
      const dedupedTypes: (string | undefined)[] = [];
      for (const entry of relayPathHistory(p.zone_history)) {
        const nid = entry.node_id;
        if (deduped.length === 0 || deduped[deduped.length - 1] !== nid) {
          if (nodeMap.has(nid)) {
            deduped.push(nid);
            dedupedTypes.push(entry.type);
          }
        }
      }

      if (deduped.length === 0) continue;
      const visited = visitedByParticipant.get(p.id) ?? new Set<string>();
      expandedMap.set(
        p.id,
        expandNodePath(deduped, edgeMap, adjacency, visited, dedupedTypes),
      );
    }

    // Step 2: Build edge usage map (which participants traverse each edge)
    // Uses canonical keys so forward and reverse traversals share one slot pool
    const edgeUsageSets = new Map<string, Set<string>>();
    for (const [participantId, expanded] of expandedMap) {
      for (let i = 0; i < expanded.length - 1; i++) {
        const key = canonicalEdgeKey(expanded[i], expanded[i + 1], edgeMap);
        let s = edgeUsageSets.get(key);
        if (!s) {
          s = new Set<string>();
          edgeUsageSets.set(key, s);
        }
        s.add(participantId);
      }
    }
    const edgeUsage = new Map<string, string[]>();
    for (const [key, s] of edgeUsageSets) {
      edgeUsage.set(key, [...s]);
    }

    // Step 3: Build slot map (for each participant+edge, their centered slot)
    // 1 player: 0, 2 players: -0.5/+0.5, 3 players: -1/0/+1, etc.
    const playerSlots = new Map<string, Map<string, number>>();
    for (const [edgeKey, pids] of edgeUsage) {
      const count = Math.min(pids.length, MAX_PARALLEL);
      for (let idx = 0; idx < pids.length; idx++) {
        const slot = idx < MAX_PARALLEL ? computeSlot(idx, count) : 0;
        let pMap = playerSlots.get(pids[idx]);
        if (!pMap) {
          pMap = new Map<string, number>();
          playerSlots.set(pids[idx], pMap);
        }
        pMap.set(edgeKey, slot);
      }
    }

    // Step 4: Build offset waypoints for each player
    const paths: PlayerPath[] = [];

    for (const p of pathParticipants) {
      const expanded = expandedMap.get(p.id);
      if (!expanded) continue;

      const pSlots = playerSlots.get(p.id);
      const waypointSegments = buildPlayerWaypoints(
        expanded,
        nodeMap,
        edgeMap,
        (key) => pSlots?.get(key) ?? 0,
        (key) => edgeUsage.get(key)?.length ?? 1,
        PARALLEL_PATH_SPACING,
      );

      if (waypointSegments.length === 0) continue;

      const segments = waypointSegments.map((seg) =>
        seg.map((w) => `${w.x},${w.y}`).join(" "),
      );
      const lastSeg = waypointSegments[waypointSegments.length - 1];
      const last = lastSeg[lastSeg.length - 1];

      paths.push({
        id: p.id,
        color: PLAYER_COLORS[p.color_index % PLAYER_COLORS.length],
        displayName: p.twitch_display_name || p.twitch_username,
        segments,
        finalNodeId: expanded[expanded.length - 1],
        finalX: last.x,
        finalY: last.y,
      });
    }

    return paths;
  });

  // Label placement (same logic as MetroDag)
  let labelAbove: Set<string> = $derived.by(() => {
    const above = new Set<string>();
    const byLayer = new Map<number, PositionedNode[]>();
    for (const node of layout.nodes) {
      const list = byLayer.get(node.layer);
      if (list) list.push(node);
      else byLayer.set(node.layer, [node]);
    }
    for (const nodes of byLayer.values()) {
      if (nodes.length < 2) continue;
      const top = nodes.reduce((a, b) => (a.y < b.y ? a : b));
      above.add(top.id);
    }
    return above;
  });

  // Compute which nodes had deaths, respecting player selection
  let nodesWithDeaths: Set<string> = $derived.by(() => {
    const result = new Set<string>();
    for (const p of pathParticipants) {
      if (!p.zone_history) continue;
      // If players are selected, only count their deaths
      if (hasHighlight && !highlightIds!.has(p.id)) continue;
      for (const entry of p.zone_history) {
        if (entry.deaths && entry.deaths > 0) {
          result.add(entry.node_id);
        }
      }
    }
    return result;
  });

  let exitTexts = $derived(parseExitTexts(graphJson));
  let entranceTexts = $derived(parseEntranceTexts(graphJson));
  let raceFinished = $derived(raceStatus === "finished");

  // Popup state
  let popupData: NodePopupData | null = $state(null);
  let popupX = $state(0);
  let popupY = $state(0);

  function onNodeClick(nodeId: string, event: PointerEvent) {
    if (anonymous) return;
    const node = nodeMap.get(nodeId);
    if (!node) return;

    const { entrances, exits } = computeConnections(
      nodeId,
      graph.edges,
      nodeMap as Map<string, DagNode>,
      undefined,
      exitTexts,
      entranceTexts,
    );
    const playersHere = computePlayersAtNode(nodeId, participants);
    const visitors = computeVisitors(
      nodeId,
      participants,
      nodeLayers,
      myParticipantId,
    );

    popupData = {
      nodeId,
      displayName: node.displayName,
      type: node.type,
      displayType: node.displayType,
      tier: node.tier,
      layer: node.layer,
      zones: node.zones,
      randomizedBosses: node.randomizedBosses,
      entrances,
      exits,
      playersHere: raceFinished ? undefined : playersHere,
      visitors,
      raceFinished,
    };
    popupX = event.clientX;
    popupY = event.clientY;
  }

  function closePopup() {
    popupData = null;
  }

  let dagContainer: HTMLElement | undefined = $state();
  let zoomableSvg: ReturnType<typeof ZoomableSvg> | undefined = $state();

  function openPopupForNode(nodeId: string) {
    const node = nodeMap.get(nodeId);
    if (!node) return;

    const { entrances, exits } = computeConnections(
      nodeId,
      graph.edges,
      nodeMap as Map<string, DagNode>,
      undefined,
      exitTexts,
      entranceTexts,
    );
    const playersHere = computePlayersAtNode(nodeId, participants);
    const visitors = computeVisitors(
      nodeId,
      participants,
      nodeLayers,
      myParticipantId,
    );

    popupData = {
      nodeId,
      displayName: node.displayName,
      type: node.type,
      displayType: node.displayType,
      tier: node.tier,
      layer: node.layer,
      zones: node.zones,
      randomizedBosses: node.randomizedBosses,
      entrances,
      exits,
      playersHere: raceFinished ? undefined : playersHere,
      visitors,
      raceFinished,
    };

    // Position popup near the SVG node element
    if (dagContainer) {
      const el = dagContainer.querySelector(
        `[data-node-id="${CSS.escape(nodeId)}"]`,
      );
      if (el) {
        const rect = el.getBoundingClientRect();
        popupX = rect.left + rect.width / 2;
        popupY = rect.top;
        return;
      }
    }
    // Fallback: center of container
    if (dagContainer) {
      const rect = dagContainer.getBoundingClientRect();
      popupX = rect.left + rect.width / 2;
      popupY = rect.top + rect.height / 2;
    }
  }

  $effect(() => {
    if (focusNodeId) {
      const node = nodeMap.get(focusNodeId);
      if (node && zoomableSvg) {
        // Center the DAG on the node, then open popup after animation
        const id = focusNodeId;
        zoomableSvg.centerOnPoint(node.x, node.y).then(() => {
          openPopupForNode(id);
        });
      } else {
        openPopupForNode(focusNodeId);
      }
    }
  });

  function truncateLabel(name: string): string {
    const short = name.includes(" - ") ? name.split(" - ").pop()! : name;
    if (short.length <= labelMaxChars) return short;
    return short.slice(0, labelMaxChars - 1) + "\u2026";
  }

  const HANDOFF_MARK_RADIUS = 7;
  const ANON_RADIUS = 7;
  const ANON_COLOR = "#A0A0A0";

  function nodeRadius(node: PositionedNode): number {
    return anonymous ? ANON_RADIUS : NODE_RADIUS[node.type];
  }

  function nodeColor(node: PositionedNode): string {
    return anonymous ? ANON_COLOR : NODE_COLORS[node.type];
  }

  function labelX(node: PositionedNode): number {
    if (labelAbove.has(node.id)) return node.x;
    return node.x - 6;
  }

  function labelY(node: PositionedNode): number {
    const r = nodeRadius(node) * nodeScale;
    if (labelAbove.has(node.id)) {
      return node.y - r - 8;
    }
    return node.y + r + LABEL_OFFSET_Y - 6;
  }

  // Trailing path segments for follow mode
  interface TrailingSegment {
    key: string;
    x1: number;
    y1: number;
    x2: number;
    y2: number;
    color: string;
    opacity: number;
  }

  let trailingPaths: TrailingSegment[] = $derived.by(() => {
    if (!follow) return [];
    const TRAIL_LENGTH = 3;
    const OPACITY_LEVELS = fullPathOpacity ? [1, 0.5, 0.2] : [0.8, 0.4, 0.15];
    const result: TrailingSegment[] = [];

    for (const p of pathParticipants) {
      if (!p.zone_history || p.zone_history.length < 2) continue;
      const color = PLAYER_COLORS[p.color_index % PLAYER_COLORS.length];
      const visited = visitedByParticipant.get(p.id) ?? new Set<string>();

      // Take last TRAIL_LENGTH+1 zone entries, dedup consecutive same-node
      const recent = relayPathHistory(p.zone_history).slice(-TRAIL_LENGTH - 1);
      const deduped: { node_id: string; type?: string }[] = [];
      for (const entry of recent) {
        if (
          deduped.length === 0 ||
          deduped[deduped.length - 1].node_id !== entry.node_id
        ) {
          if (nodeMap.has(entry.node_id)) {
            deduped.push({ node_id: entry.node_id, type: entry.type });
          }
        }
      }

      if (deduped.length < 2) continue;

      // Process each transition with graph-aware expansion (same as playerPaths)
      for (let t = deduped.length - 2; t >= 0; t--) {
        const age = deduped.length - 2 - t;
        if (age >= TRAIL_LENGTH) break;

        const from = deduped[t].node_id;
        const to = deduped[t + 1].node_id;
        const toType = deduped[t + 1].type;
        const isFog = toType === undefined || toType === "fog";

        // Expand transition: direct edge, gameplay-valid bridge, or teleport (skip)
        let expanded: string[];
        if (edgeMap.has(`${from}->${to}`) || edgeMap.has(`${to}->${from}`)) {
          expanded = [from, to];
        } else if (isFog) {
          const bridge = gameplayValidBridge(from, to, adjacency, visited);
          if (!bridge) continue;
          expanded = bridge;
        } else {
          // Non-fog teleport (e.g. roundtable warp): no trail
          continue;
        }

        // Draw each edge in the expanded path with the same opacity
        for (let i = 0; i < expanded.length - 1; i++) {
          const fromId = expanded[i];
          const toId = expanded[i + 1];
          const edgeKey = `${fromId}->${toId}`;
          const routedEdge =
            edgeMap.get(edgeKey) ?? edgeMap.get(`${toId}->${fromId}`);
          if (!routedEdge) continue;

          for (const seg of routedEdge.segments) {
            result.push({
              key: `${p.id}-${edgeKey}-${age}-${seg.x1}-${seg.y1}`,
              x1: seg.x1,
              y1: seg.y1,
              x2: seg.x2,
              y2: seg.y2,
              color,
              opacity: OPACITY_LEVELS[age] ?? 0,
            });
          }
        }
      }
    }
    return result;
  });
</script>

{#snippet dagContent()}
  <defs>
    <filter id="player-glow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur in="SourceGraphic" stdDeviation="3" result="blur" />
      <feMerge>
        <feMergeNode in="blur" />
        <feMergeNode in="SourceGraphic" />
      </feMerge>
    </filter>
  </defs>

  <!-- Base edges (dimmed) -->
  {#each layout.edges as edge}
    {#each edge.segments as seg}
      <line
        x1={seg.x1}
        y1={seg.y1}
        x2={seg.x2}
        y2={seg.y2}
        stroke={EDGE_COLOR}
        stroke-width={EDGE_STROKE_WIDTH * nodeScale}
        stroke-linecap="round"
        opacity="0.25"
      />
    {/each}
  {/each}

  <!-- Layer comparison: the layer shown in the detail panel -->
  {#if compareActive && activeLayer !== null}
    <line
      class="layer-guide"
      x1={layerXs[activeLayer]}
      x2={layerXs[activeLayer]}
      y1="0"
      y2={layout.height}
    />
  {/if}

  <!-- Player path polylines or trailing segments -->
  {#if !follow}
    {#each playerPaths as path (path.id)}
      {#each path.segments as seg}
        <polyline
          points={seg}
          fill="none"
          stroke={path.color}
          stroke-width="4"
          stroke-linecap="round"
          stroke-linejoin="round"
          opacity={hasHighlight && !highlightIds!.has(path.id)
            ? 0
            : fullPathOpacity
              ? 1
              : 0.8}
          class="player-path"
        >
          <title>{path.displayName}</title>
        </polyline>
      {/each}
    {/each}
  {:else}
    {#each trailingPaths as segment (segment.key)}
      <line
        x1={segment.x1}
        y1={segment.y1}
        x2={segment.x2}
        y2={segment.y2}
        stroke={segment.color}
        stroke-width={4 * markScale}
        stroke-linecap="round"
        opacity={segment.opacity}
      />
    {/each}
  {/if}

  <!-- Nodes -->
  {#each layout.nodes as node}
    <g
      class="dag-node"
      class:selected={popupData?.nodeId === node.id}
      data-type={anonymous ? undefined : node.type}
      data-node-id={node.id}
    >
      {#if !anonymous}<title>{node.labelName}</title>{/if}

      <g class="dag-node-shape" style="--node-scale: {nodeScale};">
        {#if anonymous}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill={nodeColor(node)}
          />
        {:else if node.type === "start"}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill={nodeColor(node)}
          />
          <polygon
            points="{node.x - 3},{node.y - 5} {node.x - 3},{node.y +
              5} {node.x + 5},{node.y}"
            fill={BG_COLOR}
          />
        {:else if node.type === "final_boss"}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill={nodeColor(node)}
          />
          <rect
            x={node.x - 4}
            y={node.y - 4}
            width="8"
            height="8"
            fill={BG_COLOR}
          />
        {:else if node.type === "mini_dungeon"}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill={nodeColor(node)}
          />
        {:else if node.type === "boss_arena"}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill={BG_COLOR}
            stroke={nodeColor(node)}
            stroke-width="3"
          />
        {:else if node.type === "major_boss"}
          <rect
            x={node.x - nodeRadius(node) * 0.7}
            y={node.y - nodeRadius(node) * 0.7}
            width={nodeRadius(node) * 1.4}
            height={nodeRadius(node) * 1.4}
            fill={nodeColor(node)}
            transform="rotate(45 {node.x} {node.y})"
          />
        {:else if node.type === "legacy_dungeon"}
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node)}
            fill="none"
            stroke={nodeColor(node)}
            stroke-width="3"
          />
          <circle
            cx={node.x}
            cy={node.y}
            r={nodeRadius(node) * 0.5}
            fill={nodeColor(node)}
          />
        {/if}
      </g>

      <!-- Death icon (opposite side of label) -->
      {#if !anonymous && nodesWithDeaths.has(node.id)}
        {@const ds = ((labelFontSize - 1) / 24) * markScale}
        {@const nr = nodeRadius(node) * nodeScale}
        {@const baseline = labelAbove.has(node.id)
          ? node.y + nr + (LABEL_OFFSET_Y - 2) * markScale
          : node.y - nr - 6 * markScale}
        <path
          d={SKULL_PATH}
          fill="var(--color-danger)"
          fill-rule="evenodd"
          transform="translate({node.x - 12 * ds} {baseline -
            24 * ds}) scale({ds})"
          class="death-icon"
          class:transparent-label={transparent}
        />
      {/if}

      <!-- Label -->
      {#if !anonymous && showLabels}
        <text
          x={labelX(node)}
          y={labelY(node)}
          text-anchor={labelAbove.has(node.id) ? "start" : "end"}
          font-size={labelFontSize}
          fill={LABEL_COLOR}
          class="dag-label"
          class:transparent-label={transparent}
          transform="rotate(-30, {labelX(node)}, {labelY(node)})"
        >
          {truncateLabel(node.labelName)}
        </text>
      {/if}
    </g>
  {/each}

  <!-- Handoff markers: a zone several runners of a team played -->
  {#if !follow}
    {#each handoffMarks as m (m.key)}
      {@const node = nodeMap.get(m.nodeId)}
      {#if node}
        {@const r = HANDOFF_MARK_RADIUS * nodeScale}
        <g
          class="handoff-mark"
          transform="translate({node.x +
            nodeRadius(node) * nodeScale * 0.7 +
            r +
            m.slot * (r * 2 + 1)} {node.y +
            nodeRadius(node) * nodeScale * 0.7 +
            r})"
          class:handoff-dimmed={hasHighlight && !highlightIds!.has(m.teamId)}
          opacity={hasHighlight && !highlightIds!.has(m.teamId) ? 0 : 1}
        >
          <circle {r} fill={BG_COLOR} stroke={m.color} stroke-width="2" />
          <text
            text-anchor="middle"
            dominant-baseline="central"
            font-size={r * 1.3}
            fill={m.color}
            class="handoff-count">{m.count}</text
          >
          <title>{m.runners}</title>
        </g>
      {/if}
    {/each}
  {/if}

  <!-- Live dots or static final dots -->
  {#if showLiveDots}
    <LivePlayerDots
      {participants}
      {nodeMap}
      {raceStatus}
      preRace={raceStatus === "setup"}
      {playerTags}
      {tagZones}
      view={followWindow}
      {markScale}
      nameLanes={fillContainer && !!containerAspect}
      {nodeScale}
    />
  {:else}
    {#each playerPaths as path (path.id)}
      <circle
        cx={path.finalX}
        cy={path.finalY}
        r={RACER_DOT_RADIUS}
        fill={path.color}
        filter="url(#player-glow)"
        opacity={hasHighlight && !highlightIds!.has(path.id) ? 0 : 1}
        class="player-dot"
        data-node-id={path.finalNodeId}
      >
        <title>{path.displayName}</title>
      </circle>
    {/each}
  {/if}
{/snippet}

{#if layout.nodes.length > 0}
  <div bind:this={dagContainer}>
    {#if follow}
      <FollowViewport
        width={layout.width}
        height={layout.height}
        {participants}
        {nodeMap}
        {raceStatus}
        {transparent}
        {maxLayers}
        {containerAspect}
        bind:visibleWindow={followWindow}
      >
        {@render dagContent()}
      </FollowViewport>
    {:else}
      <ZoomableSvg
        bind:this={zoomableSvg}
        bind:zoom={viewZoom}
        bind:panX={viewPanX}
        bind:viewScale
        bind:viewOriginX
        width={layout.width}
        height={layout.height}
        {transparent}
        onnodeclick={onNodeClick}
        onpanstart={closePopup}
      >
        {@render dagContent()}
      </ZoomableSvg>
      {#if compareActive}
        <LayerGapChart
          lines={chartLines}
          {layerXs}
          zoom={viewZoom}
          panX={viewPanX}
          {viewScale}
          {viewOriginX}
          {activeLayer}
          {pinnedLayer}
          onhover={(layer) => (shownLayer = layer ?? pinnedLayer ?? shownLayer)}
          onpin={(layer) => {
            pinnedLayer = layer;
            shownLayer = layer ?? shownLayer;
          }}
        />
        <!-- Shown from the first hover on, then it keeps the last depth. -->
        {#if activeLayer !== null}
          <LayerDetailPanel
            layer={activeLayer}
            pinned={activeLayer === pinnedLayer}
            columns={detailColumns}
            {killSwitch}
            killMode={bossKillMode}
            onkillmode={(on) => (bossKillMode = on)}
            runners={runnerLooks}
            nodes={nodeMap}
            holderNames={relayNameMap}
            onnodeclick={anonymous ? undefined : openPopupForNode}
          />
        {/if}
      {:else if layerGaps && highlightIds?.size === 1}
        <p class="layer-gap-hint">
          Select another runner to compare depth by depth
        </p>
      {/if}
    {/if}
    {#if popupData}
      <NodePopup
        data={popupData}
        x={popupX}
        y={popupY}
        onclose={closePopup}
        {onzonecodex}
      />
    {/if}
  </div>
{/if}

<style>
  .layer-guide {
    stroke: var(--color-purple);
    stroke-width: 2;
    stroke-dasharray: 6 6;
    opacity: 0.6;
    pointer-events: none;
  }

  .layer-gap-hint {
    margin: 0.5rem 0 0;
    color: var(--color-text-secondary);
    font-size: var(--font-size-sm);
  }

  .dag-label {
    user-select: none;
    cursor: pointer;
    font-family:
      system-ui,
      -apple-system,
      sans-serif;
    paint-order: stroke;
    stroke: var(--color-surface, #1a1a2e);
    stroke-width: 4px;
    stroke-linejoin: round;
  }

  .transparent-label {
    stroke: transparent;
  }

  .dag-node {
    cursor: pointer;
  }

  .dag-node-shape {
    transform-box: fill-box;
    transform-origin: center;
    transform: scale(var(--node-scale, 1));
    transition: transform 0.15s ease;
  }

  .dag-node:hover .dag-node-shape,
  .dag-node.selected .dag-node-shape {
    transform: scale(calc(var(--node-scale, 1) * 1.3));
  }

  .player-path {
    transition: opacity 200ms ease;
  }

  .handoff-mark {
    pointer-events: auto;
    transition: opacity 200ms ease;
  }

  .handoff-mark.handoff-dimmed {
    pointer-events: none;
  }

  .handoff-count {
    font-weight: 700;
    pointer-events: none;
  }

  .player-dot {
    pointer-events: auto;
    cursor: pointer;
    transition: opacity 200ms ease;
  }
</style>
