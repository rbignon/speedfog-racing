/**
 * Layer-by-layer comparison of runners, for the gap chart and the layer
 * detail panel under the map: when each runner entered each layer, the node
 * they left it through, the time it took, the gap to the first of a
 * selection, and the whole field's reference time per node. Pure functions,
 * no DOM.
 *
 * Conventions (docs/LAYER_COMPARISON.md): a layer's arrival is the first
 * history entry on it; its node is the one the runner left it through; its
 * deaths are the ones recorded between its arrival and the next layer's, and
 * so are a relay team's holders.
 */

import type { ZoneHistoryEntry } from "$lib/zone-history";
import { relayRunnerNames } from "$lib/relay";
import { isOutOfRace } from "$lib/format";
import { BASE_GAP, NODE_AREA } from "$lib/dag/constants";

/** A boss kill on a node of a layer. */
export interface NodeKill {
  nodeId: string;
  /** The first kill's IGT minus the first entry on the node in the whole
   * history; null when negative (a clock set back: unknown). */
  killMs: number | null;
}

/** Shared by every visit without a kill: a timeline holds one per layer. */
const NO_KILLS: readonly NodeKill[] = [];
/** Shared by every visit that names no holder (solo runners, histories from
 * before the server stamped runners). */
const NO_HOLDERS: readonly string[] = [];
const NO_TAKES: Readonly<NonNullable<ZoneHistoryEntry["relay_takes"]>> = [];

export interface LayerVisit {
  /** IGT of the first history entry on a node of this layer. */
  arrivalIgt: number;
  /** First node entered on the layer. */
  firstNodeId: string;
  /** Node the runner left the layer through (the latest one while open). */
  exitNodeId: string;
  /** IGT of the first entry on the exit node within the layer's window. */
  exitEntryIgt: number;
  /** Next layer's arrival (or the finish) minus this one; null while open. */
  timeOnLayerMs: number | null;
  /** Next layer's arrival minus `exitEntryIgt`: the time spent in the node
   * the runner cleared the layer through, after any detour. */
  timeThroughNodeMs: number | null;
  /** Deaths of the entries recorded in the layer's time window. */
  deaths: number;
  /** One per node of this layer with a recorded boss kill, wherever in the
   * history the kill landed. */
  kills: readonly NodeKill[];
  /** A relay team's holders in the layer's time window, as participant ids in
   * play order: the holder at its arrival, then each new one an entry or a
   * recorded take names. Empty when the history names no runner. */
  holders: readonly string[];
}

export interface RunnerTimeline {
  /** Index = layer. Null: not reached, or not placeable from the history. */
  layers: (LayerVisit | null)[];
  /** Deepest layer with a history entry, -1 for none. */
  deepestLayer: number;
  /** Final IGT, only for a finished runner. */
  finishIgt: number | null;
  /** The runner's participant status the timeline was built from. */
  status: string;
}

export function buildRunnerTimeline(
  history: ZoneHistoryEntry[] | null,
  nodeLayers: Map<string, number>,
  totalLayers: number,
  status: string,
  igtMs: number,
): RunnerTimeline {
  const finishIgt = status === "finished" ? igtMs : null;
  const entries: { layer: number; entry: ZoneHistoryEntry }[] = [];
  for (const entry of history ?? []) {
    const layer = nodeLayers.get(entry.node_id);
    if (layer !== undefined && layer < totalLayers) {
      entries.push({ layer, entry });
    }
  }

  const firstIdx = new Map<number, number>();
  entries.forEach(({ layer }, i) => {
    if (!firstIdx.has(layer)) firstIdx.set(layer, i);
  });

  // A node's kill time runs from its first entry in the whole history, and
  // goes on its own layer's visit: a runner who left a boss unbeaten and
  // came back from a deeper layer to kill it has the detour counted, as in
  // the server's boss stats, not a time from the re-entry.
  const firstEntryIgt = new Map<string, number>();
  const killsByLayer = new Map<number, NodeKill[]>();
  for (const { layer, entry } of entries) {
    const { node_id, boss_kill_igt_ms } = entry;
    if (!firstEntryIgt.has(node_id)) firstEntryIgt.set(node_id, entry.igt_ms);
    if (boss_kill_igt_ms === undefined) continue;
    const layerKills = killsByLayer.get(layer);
    if (layerKills?.some((k) => k.nodeId === node_id)) continue;
    const killMs = boss_kill_igt_ms - firstEntryIgt.get(node_id)!;
    const kill = { nodeId: node_id, killMs: killMs < 0 ? null : killMs };
    if (layerKills) layerKills.push(kill);
    else killsByLayer.set(layer, [kill]);
  }

  // A relay team's holders: `holderBefore[i]` holds the baton as entry i
  // begins, `named[i]` lists the new holders entry i names (its own runner,
  // then its recorded takes). A backtrack goes back to a zone already played
  // and names nobody; an entry that names nobody keeps the holder. The
  // runner who writes a layer's arrival crossed its fog gate, so held the
  // baton at the end of the window before: a swap no take recorded (a
  // receiver who did not re-enter the zone) goes there, where it happened.
  const arrivals = new Set(firstIdx.values());
  const holderBefore: (string | null)[] = [];
  const named: (string[] | null)[] = [];
  let holder: string | null = null;
  entries.forEach(({ entry }, i) => {
    const own = entry.type === "backtrack" ? undefined : entry.runner_id;
    if (own && own !== holder && i > 0 && arrivals.has(i)) {
      holder = own;
      (named[i - 1] ??= []).push(holder);
    }
    holderBefore.push(holder);
    let changes: string[] | null = null;
    if (entry.type !== "backtrack") {
      if (own && own !== holder) {
        holder = own;
        (changes ??= []).push(holder);
      }
      for (const take of entry.relay_takes ?? NO_TAKES) {
        if (take.runner_id !== holder) {
          holder = take.runner_id;
          (changes ??= []).push(holder);
        }
      }
    }
    named.push(changes);
  });

  // A layer the history can place: reached, and not first recorded after
  // the next layer.
  const placed = (layer: number): boolean => {
    const start = firstIdx.get(layer);
    if (start === undefined) return false;
    const next = firstIdx.get(layer + 1);
    return next === undefined || next > start;
  };

  const layers: (LayerVisit | null)[] = Array.from(
    { length: totalLayers },
    () => null,
  );
  let deepestLayer = -1;

  for (const [layer, start] of firstIdx) {
    deepestLayer = Math.max(deepestLayer, layer);
    if (!placed(layer)) continue;

    // The layer's window runs to the next deeper layer's first entry.
    let end = start + 1;
    while (
      end < entries.length &&
      !(entries[end].layer > layer && firstIdx.get(entries[end].layer) === end)
    ) {
      end++;
    }

    const arrivalIgt = entries[start].entry.igt_ms;
    let exitNodeId = entries[start].entry.node_id;
    let deaths = 0;
    const atArrival = holderBefore[start];
    const holders: string[] = atArrival === null ? [] : [atArrival];
    for (let i = start; i < end; i++) {
      if (entries[i].layer === layer) exitNodeId = entries[i].entry.node_id;
      deaths += entries[i].entry.deaths ?? 0;
      const changes = named[i];
      if (changes) holders.push(...changes);
    }
    let exitEntryIgt = arrivalIgt;
    for (let i = start; i < end; i++) {
      if (entries[i].entry.node_id === exitNodeId) {
        exitEntryIgt = entries[i].entry.igt_ms;
        break;
      }
    }
    let leftIgt: number | null = null;
    if (layer + 1 === totalLayers) {
      leftIgt = finishIgt;
    } else if (placed(layer + 1)) {
      leftIgt = entries[firstIdx.get(layer + 1)!].entry.igt_ms;
    }

    layers[layer] = {
      arrivalIgt,
      firstNodeId: entries[start].entry.node_id,
      exitNodeId,
      exitEntryIgt,
      // A clock that went back (a backup restore) makes a negative time:
      // unknown, never a record.
      timeOnLayerMs:
        leftIgt === null || leftIgt < arrivalIgt ? null : leftIgt - arrivalIgt,
      timeThroughNodeMs:
        leftIgt === null || leftIgt < exitEntryIgt
          ? null
          : leftIgt - exitEntryIgt,
      deaths,
      kills: killsByLayer.get(layer) ?? NO_KILLS,
      holders: holders.length > 0 ? holders : NO_HOLDERS,
    };
  }

  return { layers, deepestLayer, finishIgt, status };
}

export interface TimelineRun {
  id: string;
  zone_history: ZoneHistoryEntry[] | null;
  status: string;
  igt_ms: number;
}

/** Timelines already built, keyed by the zone history they came from: a
 * runner's history array is only ever replaced, never edited in place. */
const timelineCache = new WeakMap<
  ZoneHistoryEntry[],
  {
    nodeLayers: Map<string, number>;
    totalLayers: number;
    status: string;
    finishIgt: number | null;
    timeline: RunnerTimeline;
  }
>();

/**
 * One timeline per run, keyed by participant id. A run whose history,
 * status and finish time are unchanged gets its previous timeline back, so
 * one runner's new zone rebuilds that runner's timeline only.
 */
export function buildTimelines(
  runs: TimelineRun[],
  nodeLayers: Map<string, number>,
  totalLayers: number,
): Map<string, RunnerTimeline> {
  const map = new Map<string, RunnerTimeline>();
  for (const run of runs) {
    const history = run.zone_history;
    // A playing runner's live IGT never enters its timeline; a finish does.
    const finishIgt = run.status === "finished" ? run.igt_ms : null;
    const hit = history ? timelineCache.get(history) : undefined;
    if (
      hit &&
      hit.nodeLayers === nodeLayers &&
      hit.totalLayers === totalLayers &&
      hit.status === run.status &&
      hit.finishIgt === finishIgt
    ) {
      map.set(run.id, hit.timeline);
      continue;
    }
    const timeline = buildRunnerTimeline(
      history,
      nodeLayers,
      totalLayers,
      run.status,
      run.igt_ms,
    );
    if (history) {
      timelineCache.set(history, {
        nodeLayers,
        totalLayers,
        status: run.status,
        finishIgt,
        timeline,
      });
    }
    map.set(run.id, timeline);
  }
  return map;
}

/** The timelines of the given ids, in the ids' order; unknown ids skipped. */
export function pickTimelines(
  timelines: Map<string, RunnerTimeline>,
  ids: Iterable<string>,
): Map<string, RunnerTimeline> {
  const picked = new Map<string, RunnerTimeline>();
  for (const id of ids) {
    const timeline = timelines.get(id);
    if (timeline) picked.set(id, timeline);
  }
  return picked;
}

/** Arrival IGT at a layer; `index === layers.length` is the finish. */
function arrivalAt(t: RunnerTimeline, index: number): number | null {
  if (index === t.layers.length) return t.finishIgt;
  return t.layers[index]?.arrivalIgt ?? null;
}

/**
 * Each runner's gap to the first of the selection to enter each layer,
 * indexed 0..totalLayers (the last index is the finish). Null where the
 * runner has no arrival; the first in, ties included, gets 0.
 */
export function selectionGaps(
  timelines: Map<string, RunnerTimeline>,
  totalLayers: number,
): Map<string, (number | null)[]> {
  const gaps = new Map<string, (number | null)[]>();
  for (const id of timelines.keys()) gaps.set(id, []);
  for (let index = 0; index <= totalLayers; index++) {
    let first = Infinity;
    for (const t of timelines.values()) {
      const arrival = arrivalAt(t, index);
      if (arrival !== null && arrival < first) first = arrival;
    }
    for (const [id, t] of timelines) {
      const arrival = arrivalAt(t, index);
      gaps.get(id)!.push(arrival === null ? null : arrival - first);
    }
  }
  return gaps;
}

export interface GapSeries {
  /** Gap at each layer entry (index totalLayers: the finish); a layer the
   * runner has no arrival on is skipped, so the line joins its neighbours. */
  points: { index: number; gapMs: number }[];
  /** Deaths on a finished layer, drawn on its segment: `midGapMs` is the
   * segment's middle height. An open layer has no segment, so no mark. */
  deathMarks: { layer: number; count: number; midGapMs: number }[];
  /** The runner is out of the race: the line ends on a terminus. */
  terminus: boolean;
}

export function gapSeries(
  timeline: RunnerTimeline,
  gaps: (number | null)[],
): GapSeries {
  const points: GapSeries["points"] = [];
  gaps.forEach((gapMs, index) => {
    if (gapMs !== null) points.push({ index, gapMs });
  });
  const deathMarks: GapSeries["deathMarks"] = [];
  timeline.layers.forEach((visit, layer) => {
    const from = gaps[layer];
    const to = gaps[layer + 1];
    if (
      visit &&
      visit.deaths > 0 &&
      visit.timeOnLayerMs !== null &&
      from != null &&
      to != null
    ) {
      deathMarks.push({
        layer,
        count: visit.deaths,
        midGapMs: (from + to) / 2,
      });
    }
  });
  return { points, deathMarks, terminus: isOutOfRace(timeline.status) };
}

export interface SwapMark {
  layer: number;
  gapMs: number;
  /** The layer has no known exit (a playing team's current one, an out
   * team's last): the mark sits at its entry. */
  open: boolean;
  /** One "Giver -> Taker" per handoff on the layer, in order. */
  labels: string[];
}

/**
 * A relay team's baton swaps, one mark per layer whose holders changed, read
 * from the layer's `holders` and named from `names` (an id it lacks is
 * skipped). The mark sits on the layer's segment middle when both its ends
 * are known, else at its entry gap (the chart draws it just inside the
 * layer, past the line's end). A layer with no known entry gap has none.
 */
export function swapMarks(
  timeline: RunnerTimeline,
  gaps: (number | null)[],
  names: ReadonlyMap<string, string>,
): SwapMark[] {
  const marks: SwapMark[] = [];
  timeline.layers.forEach((visit, layer) => {
    const from = gaps[layer];
    if (!visit || visit.holders.length < 2 || from == null) return;
    const holders = relayRunnerNames(visit.holders, names);
    if (holders.length < 2) return;
    const labels = holders
      .slice(1)
      .map((to, i) => `${holders[i]} \u2192 ${to}`);
    const to = gaps[layer + 1];
    marks.push(
      to == null
        ? { layer, gapMs: from, open: true, labels }
        : { layer, gapMs: (from + to) / 2, open: false, labels },
    );
  });
  return marks;
}

export interface NodeFieldStats {
  bestMs: number;
  medianMs: number;
  count: number;
  /** Every runner's time through the node, ascending. */
  samples: number[];
}

/**
 * The field's reference per node: the time through the node of every runner
 * who left a layer through it. A disqualified run never sets the reference.
 */
export function computeFieldStats(
  timelines: Iterable<RunnerTimeline>,
): Map<string, NodeFieldStats> {
  const byNode = new Map<string, number[]>();
  for (const timeline of timelines) {
    if (timeline.status === "disqualified") continue;
    for (const visit of timeline.layers) {
      if (!visit || visit.timeThroughNodeMs === null) continue;
      const samples = byNode.get(visit.exitNodeId);
      if (samples) samples.push(visit.timeThroughNodeMs);
      else byNode.set(visit.exitNodeId, [visit.timeThroughNodeMs]);
    }
  }
  const stats = new Map<string, NodeFieldStats>();
  for (const [nodeId, samples] of byNode) stats.set(nodeId, statsOf(samples));
  return stats;
}

/**
 * The field's kill times per node of `killNodes`: the non-null kill time of
 * every runner who has one. A disqualified run never sets the reference.
 */
export function computeKillStats(
  timelines: Iterable<RunnerTimeline>,
  killNodes: ReadonlySet<string>,
): Map<string, NodeFieldStats> {
  const byNode = new Map<string, number[]>();
  for (const timeline of timelines) {
    if (timeline.status === "disqualified") continue;
    for (const visit of timeline.layers) {
      if (!visit) continue;
      for (const { nodeId, killMs } of visit.kills) {
        if (killMs === null || !killNodes.has(nodeId)) continue;
        const samples = byNode.get(nodeId);
        if (samples) samples.push(killMs);
        else byNode.set(nodeId, [killMs]);
      }
    }
  }
  const stats = new Map<string, NodeFieldStats>();
  for (const [nodeId, samples] of byNode) stats.set(nodeId, statsOf(samples));
  return stats;
}

function statsOf(samples: number[]): NodeFieldStats {
  samples.sort((a, b) => a - b);
  const mid = Math.floor(samples.length / 2);
  const medianMs =
    samples.length % 2 === 1
      ? samples[mid]
      : (samples[mid - 1] + samples[mid]) / 2;
  return { bestMs: samples[0], medianMs, count: samples.length, samples };
}

/** 1 + the number of strictly faster samples: ties share a rank. */
export function fieldRank(stats: NodeFieldStats, ms: number): number {
  let faster = 0;
  for (const sample of stats.samples) {
    if (sample >= ms) break;
    faster++;
  }
  return faster + 1;
}

/**
 * done: the runner left the layer; live: still on it (playing); out: left
 * the race on it; unknown: left it, but the history missed when.
 */
export type DetailState = "done" | "live" | "out" | "unknown";

export interface DetailRow {
  id: string;
  state: DetailState;
  entryGapMs: number | null;
  /** done: time on the layer; live: time so far; otherwise null. */
  timeMs: number | null;
  /** done only: the time minus the selection's best on the layer: on a kill
   * column the fastest kill over the layer's kill columns, otherwise the
   * shortest time on the layer over every selected runner. */
  vsBestMs: number | null;
  /** done only: rank of the time through the node among the field. */
  fieldRank: number | null;
  deaths: number;
  /** The node first entered, when the runner left through another one. */
  backedOutOf: string | null;
  detourMs: number | null;
  /** A relay team's holders on the layer (`LayerVisit.holders`). */
  holders: readonly string[];
}

export interface DetailColumn {
  nodeId: string;
  /** depth: time on the layer; kill: time to the node's boss kill. */
  metric: "depth" | "kill";
  field: NodeFieldStats | null;
  rows: DetailRow[];
}

export interface DetailRunner {
  id: string;
  /** Live IGT, for a playing runner's time so far. */
  igtMs: number;
  timeline: RunnerTimeline;
}

const STATE_ORDER: Record<DetailState, number> = {
  done: 0,
  live: 1,
  unknown: 2,
  out: 3,
};

function fastestDone(column: DetailColumn): number {
  let best = Infinity;
  for (const row of column.rows) {
    if (row.state === "done" && row.timeMs !== null && row.timeMs < best) {
      best = row.timeMs;
    }
  }
  return best;
}

/**
 * The layer detail: one column per node the runners left the layer
 * through, the fastest node first, each runner's row in it.
 */
export function buildLayerDetail(
  layer: number,
  runners: DetailRunner[],
  gaps: Map<string, (number | null)[]>,
  field: Map<string, NodeFieldStats>,
  killField: Map<string, NodeFieldStats> | null = null,
): DetailColumn[] {
  const columns = new Map<string, DetailColumn>();
  const visits = new Map<string, LayerVisit>();
  const igts = new Map<string, number>();
  for (const { id, igtMs, timeline } of runners) {
    const visit = timeline.layers[layer];
    if (!visit) continue;
    visits.set(id, visit);
    igts.set(id, igtMs);

    let state: DetailState;
    let timeMs: number | null = null;
    if (visit.timeOnLayerMs !== null) {
      state = "done";
      timeMs = visit.timeOnLayerMs;
    } else if (
      layer === timeline.deepestLayer &&
      timeline.status === "playing"
    ) {
      state = "live";
      timeMs = Math.max(0, igtMs - visit.arrivalIgt);
    } else if (
      layer === timeline.deepestLayer &&
      isOutOfRace(timeline.status)
    ) {
      state = "out";
    } else {
      // Left the layer (or finished) but the history missed when.
      state = "unknown";
    }

    const stats = field.get(visit.exitNodeId) ?? null;
    const backedOut = visit.exitNodeId !== visit.firstNodeId;
    let column = columns.get(visit.exitNodeId);
    if (!column) {
      column = {
        nodeId: visit.exitNodeId,
        metric: "depth",
        field: stats,
        rows: [],
      };
      columns.set(visit.exitNodeId, column);
    }
    column.rows.push({
      id,
      state,
      entryGapMs: gaps.get(id)?.[layer] ?? null,
      timeMs,
      vsBestMs: null,
      fieldRank:
        state === "done" && stats && visit.timeThroughNodeMs !== null
          ? fieldRank(stats, visit.timeThroughNodeMs)
          : null,
      deaths: visit.deaths,
      backedOutOf: backedOut ? visit.firstNodeId : null,
      detourMs:
        backedOut && visit.exitEntryIgt >= visit.arrivalIgt
          ? visit.exitEntryIgt - visit.arrivalIgt
          : null,
      holders: visit.holders,
    });
  }

  const result = [...columns.values()];
  const best = Math.min(...result.map(fastestDone));
  for (const column of result) {
    for (const row of column.rows) {
      if (row.state === "done" && row.timeMs !== null) {
        row.vsBestMs = row.timeMs - best;
      }
    }
    column.rows.sort(
      (a, b) =>
        STATE_ORDER[a.state] - STATE_ORDER[b.state] ||
        (a.timeMs ?? 0) - (b.timeMs ?? 0) ||
        a.id.localeCompare(b.id),
    );
  }
  result.sort((a, b) => {
    const fa = fastestDone(a);
    const fb = fastestDone(b);
    if (fa !== fb) return fa < fb ? -1 : 1;
    return a.nodeId.localeCompare(b.nodeId);
  });
  // The order above is the depth order: the switch never reorders columns.
  if (killField) {
    const killColumns: DetailColumn[] = [];
    for (const column of result) {
      const stats = killField.get(column.nodeId);
      if (!stats) continue;
      toKillColumn(column, stats, layer, runners, visits, igts);
      killColumns.push(column);
    }
    // Kills compare across the depth like depth times, never with them.
    const bestKill = Math.min(...killColumns.map(fastestDone));
    for (const column of killColumns) {
      for (const row of column.rows) {
        if (row.state === "done" && row.timeMs !== null) {
          row.vsBestMs = row.timeMs - bestKill;
        }
      }
    }
  }
  return result;
}

/** Turns a depth column into a kill column, in place. Its rows' vs best is
 * left to the caller, which compares kills across the layer's columns. */
function toKillColumn(
  column: DetailColumn,
  stats: NodeFieldStats,
  layer: number,
  runners: DetailRunner[],
  visits: Map<string, LayerVisit>,
  igts: Map<string, number>,
): void {
  const timelines = new Map(runners.map((r) => [r.id, r.timeline]));
  for (const row of column.rows) {
    const visit = visits.get(row.id)!;
    const timeline = timelines.get(row.id)!;
    const kill = visit.kills.find((k) => k.nodeId === column.nodeId);
    row.vsBestMs = null;
    row.fieldRank = null;
    row.timeMs = null;
    if (kill && kill.killMs !== null) {
      row.state = "done";
      row.timeMs = kill.killMs;
      row.fieldRank = fieldRank(stats, kill.killMs);
    } else if (!kill && layer === timeline.deepestLayer) {
      if (timeline.status === "playing") {
        row.state = "live";
        row.timeMs = Math.max(0, igts.get(row.id)! - visit.exitEntryIgt);
      } else {
        row.state = isOutOfRace(timeline.status) ? "out" : "unknown";
      }
    } else {
      row.state = "unknown";
    }
  }
  column.metric = "kill";
  column.field = stats;
  column.rows.sort(
    (a, b) =>
      STATE_ORDER[a.state] - STATE_ORDER[b.state] ||
      (a.timeMs ?? 0) - (b.timeMs ?? 0) ||
      a.id.localeCompare(b.id),
  );
}

/** Distance between two layer columns when there is only one to measure. */
const DEFAULT_COLUMN_SPACING = BASE_GAP + NODE_AREA;

/**
 * Where each layer is entered, on the fog gate halfway between its column
 * and the previous one: gate L is layer L's entry, the last gate is the
 * finish, half a spacing past the last column. The chart segment between
 * two gates sits right under the layer's nodes.
 */
export function gateXs(layerXs: number[]): number[] {
  const n = layerXs.length;
  if (n === 0) return [];
  const firstHalf =
    (n > 1 ? layerXs[1] - layerXs[0] : DEFAULT_COLUMN_SPACING) / 2;
  const lastHalf =
    (n > 1 ? layerXs[n - 1] - layerXs[n - 2] : DEFAULT_COLUMN_SPACING) / 2;
  const gates = [layerXs[0] - firstHalf];
  for (let i = 1; i < n; i++) gates.push((layerXs[i - 1] + layerXs[i]) / 2);
  gates.push(layerXs[n - 1] + lastHalf);
  return gates;
}

/** The layer whose column holds x (between its gate and the next one). */
export function layerAtX(x: number, gates: number[]): number | null {
  for (let layer = 0; layer < gates.length - 1; layer++) {
    if (x >= gates[layer] && x < gates[layer + 1]) return layer;
  }
  return null;
}

const TICK_STEPS_MS = [1, 2, 5, 10, 20, 30, 60].map((m) => m * 60_000);
const MAX_TICK_INTERVALS = 5;

/** The y axis: the smallest step keeping at most five intervals, the top
 * rounded up to it, one step minimum. */
export function gapTicks(maxGapMs: number): { stepMs: number; topMs: number } {
  const stepMs =
    TICK_STEPS_MS.find((s) => Math.ceil(maxGapMs / s) <= MAX_TICK_INTERVALS) ??
    TICK_STEPS_MS[TICK_STEPS_MS.length - 1];
  return {
    stepMs,
    topMs: Math.max(stepMs, Math.ceil(maxGapMs / stepMs) * stepMs),
  };
}

/** Moves a pinned layer one column, starting from an end when none is. */
export function stepLayer(
  current: number | null,
  delta: 1 | -1,
  totalLayers: number,
): number {
  if (current === null) return delta > 0 ? 0 : totalLayers - 1;
  return Math.min(totalLayers - 1, Math.max(0, current + delta));
}

/**
 * What a key does on the focused chart: the new pin, or null when the chart
 * leaves the key alone. Escape only belongs to the chart while a layer is
 * pinned; otherwise it is left to the page (the leaderboard clears the
 * selection on an Escape nothing else handled).
 */
export function chartKey(
  key: string,
  pinnedLayer: number | null,
  activeLayer: number | null,
  totalLayers: number,
): { pin: number | null } | null {
  if (key === "ArrowLeft" || key === "ArrowRight") {
    return {
      pin: stepLayer(
        pinnedLayer ?? activeLayer,
        key === "ArrowRight" ? 1 : -1,
        totalLayers,
      ),
    };
  }
  if (key === "Escape" && pinnedLayer !== null) return { pin: null };
  return null;
}
