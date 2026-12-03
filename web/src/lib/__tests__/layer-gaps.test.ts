import { describe, it, expect } from "vitest";
import {
  buildLayerDetail,
  buildRunnerTimeline,
  buildTimelines,
  chartKey,
  computeFieldStats,
  computeKillStats,
  fieldRank,
  gapSeries,
  gapTicks,
  gateXs,
  layerAtX,
  selectionGaps,
  stepLayer,
  swapMarks,
} from "$lib/layer-gaps";
import type { ZoneHistoryEntry } from "$lib/zone-history";

// A 4-layer seed: the start (0), two branches on layers 1 and 2, the final
// boss (3).
const NODE_LAYERS = new Map([
  ["start", 0],
  ["a1", 1],
  ["b1", 1],
  ["a2", 2],
  ["b2", 2],
  ["boss", 3],
]);
const T = 4;

function at(
  node_id: string,
  igt_ms: number,
  extra: Partial<ZoneHistoryEntry> = {},
): ZoneHistoryEntry {
  return { node_id, igt_ms, ...extra };
}

function timeline(
  history: ZoneHistoryEntry[] | null,
  status = "finished",
  igtMs = 100_000,
) {
  return buildRunnerTimeline(history, NODE_LAYERS, T, status, igtMs);
}

describe("buildRunnerTimeline", () => {
  it("times a direct run layer by layer, the last layer up to the finish", () => {
    const t = timeline([
      at("start", 0),
      at("a1", 10_000),
      at("a2", 40_000, { deaths: 1 }),
      at("boss", 70_000),
    ]);
    expect(t.layers.map((v) => v?.timeOnLayerMs)).toEqual([
      10_000, 30_000, 30_000, 30_000,
    ]);
    expect(t.layers.map((v) => v?.deaths)).toEqual([0, 0, 1, 0]);
    expect(t.finishIgt).toBe(100_000);
    expect(t.deepestLayer).toBe(3);
  });

  it("keeps the first arrival when a runner warps back into the same node", () => {
    // Died in a1, respawned at the start grace, ran back into a1.
    const t = timeline([
      at("start", 0),
      at("a1", 10_000, { deaths: 1 }),
      at("start", 15_000, { type: "backtrack" }),
      at("a1", 20_000),
      at("a2", 50_000),
      at("boss", 60_000),
    ]);
    expect(t.layers[1]).toMatchObject({
      arrivalIgt: 10_000,
      firstNodeId: "a1",
      exitNodeId: "a1",
      timeOnLayerMs: 40_000,
      timeThroughNodeMs: 40_000,
      deaths: 1,
    });
    // The run back through the start node is layer 1's time, not layer 0's.
    expect(t.layers[0]?.timeOnLayerMs).toBe(10_000);
  });

  it("gives a back-out to the node the runner left through, with its detour", () => {
    const t = timeline([
      at("start", 0),
      at("a1", 10_000),
      at("start", 25_000, { type: "backtrack", deaths: 1 }),
      at("b1", 30_000, { deaths: 2 }),
      at("a2", 60_000),
      at("boss", 70_000),
    ]);
    expect(t.layers[1]).toMatchObject({
      firstNodeId: "a1",
      exitNodeId: "b1",
      exitEntryIgt: 30_000,
      timeOnLayerMs: 50_000,
      timeThroughNodeMs: 30_000,
      // The death during the detour through layer 0 lands on layer 1.
      deaths: 3,
    });
    expect(t.layers[0]?.deaths).toBe(0);
  });

  it("leaves a playing runner's current layer open", () => {
    const t = timeline(
      [at("start", 0), at("a1", 10_000, { deaths: 2 })],
      "playing",
      25_000,
    );
    expect(t.layers[1]).toMatchObject({
      arrivalIgt: 10_000,
      exitNodeId: "a1",
      timeOnLayerMs: null,
      timeThroughNodeMs: null,
      deaths: 2,
    });
    expect(t.layers[2]).toBeNull();
    expect(t.deepestLayer).toBe(1);
    expect(t.finishIgt).toBeNull();
  });

  it("leaves an abandoned runner's deepest layer open, with no finish", () => {
    const t = timeline(
      [at("start", 0), at("a1", 10_000), at("a2", 30_000, { deaths: 4 })],
      "abandoned",
      90_000,
    );
    expect(t.layers[2]).toMatchObject({ timeOnLayerMs: null, deaths: 4 });
    expect(t.deepestLayer).toBe(2);
    expect(t.finishIgt).toBeNull();
  });

  it("drops a layer recorded after the next one, and the time of the layer before it", () => {
    const t = timeline([
      at("start", 0),
      at("a2", 20_000),
      at("a1", 30_000),
      at("boss", 50_000),
    ]);
    expect(t.layers[1]).toBeNull();
    expect(t.layers[0]?.timeOnLayerMs).toBeNull();
    expect(t.layers[2]?.timeOnLayerMs).toBe(30_000);
  });

  it("leaves a missing layer empty and the layer before it untimed", () => {
    const t = timeline([at("start", 0), at("a2", 30_000), at("boss", 50_000)]);
    expect(t.layers[1]).toBeNull();
    expect(t.layers[0]?.timeOnLayerMs).toBeNull();
    expect(t.layers[2]?.timeOnLayerMs).toBe(20_000);
  });

  it("ignores entries on nodes outside the graph", () => {
    const t = timeline(
      [
        at("start", 0),
        at("roundtable", 5_000, { deaths: 3 }),
        at("a1", 10_000),
      ],
      "playing",
      12_000,
    );
    expect(t.layers[0]).toMatchObject({ timeOnLayerMs: 10_000, deaths: 0 });
  });

  it("has nothing for a runner with no history", () => {
    const t = timeline(null, "ready", 0);
    expect(t.layers).toEqual([null, null, null, null]);
    expect(t.deepestLayer).toBe(-1);
  });
});

describe("relay holders per layer", () => {
  const r1 = { runner_id: "r1" };
  const r2 = { runner_id: "r2" };
  const holders = (history: ZoneHistoryEntry[], status = "finished") =>
    timeline(history, status).layers.map((v) => v?.holders);

  it("names the holder at each arrival first, then each take of the layer", () => {
    expect(
      holders([
        at("start", 0, { type: "spawn", ...r1 }),
        at("a1", 10_000, {
          type: "fog",
          ...r1,
          relay_takes: [{ runner_id: "r2", igt_ms: 15_000 }],
        }),
        // The receiver's arrival re-fires the zone's entry flag.
        at("a1", 15_100, { type: "fog", ...r2 }),
        at("a2", 40_000, { type: "fog", ...r2 }),
        at("boss", 70_000, {
          type: "fog",
          ...r2,
          relay_takes: [{ runner_id: "r1", igt_ms: 80_000 }],
        }),
      ]),
    ).toEqual([["r1"], ["r1", "r2"], ["r2"], ["r2", "r1"]]);
  });

  it("puts a swap known only from the entries on the layer of the new holder's first entry", () => {
    expect(
      holders([
        at("start", 0, r1),
        at("a1", 10_000, r1),
        at("a1", 15_100, r2),
        at("a2", 40_000, r2),
        at("boss", 70_000, r2),
      ]),
    ).toEqual([["r1"], ["r1", "r2"], ["r2"], ["r2"]]);
  });

  it("credits a swap no take recorded to the depth whose gate the new holder crossed", () => {
    // The receiver did not re-enter the zone: their first entry is the next
    // layer's arrival, so they held the baton at the end of the layer before.
    expect(
      holders([
        at("start", 0, r1),
        at("a1", 10_000, r1),
        at("a2", 40_000, r2),
        at("boss", 70_000, r2),
      ]),
    ).toEqual([["r1"], ["r1", "r2"], ["r2"], ["r2"]]);
  });

  it("puts a take recorded during a detour on the depth where the time went, like its deaths", () => {
    const t = timeline([
      at("start", 0, r1),
      at("a1", 10_000, r1),
      at("a2", 40_000, r1),
      // Warped back to the start, then through the other branch.
      at("start", 50_000, { type: "backtrack", ...r1 }),
      at("b1", 55_000, {
        ...r1,
        deaths: 1,
        relay_takes: [{ runner_id: "r2", igt_ms: 60_000 }],
      }),
      at("b2", 70_000, r2),
      at("boss", 90_000, r2),
    ]);
    expect(t.layers.map((v) => v?.holders)).toEqual([
      ["r1"],
      ["r1"],
      ["r1", "r2"],
      ["r2"],
    ]);
    expect(t.layers.map((v) => v?.deaths)).toEqual([0, 0, 1, 0]);
  });

  it("reads no holder from a backtrack, and a self-retake changes nothing", () => {
    expect(
      holders([
        at("start", 0, r1),
        at("a1", 10_000, {
          ...r1,
          relay_takes: [{ runner_id: "r1", igt_ms: 12_000 }],
        }),
        at("start", 13_000, { type: "backtrack", ...r2 }),
        at("a2", 40_000, r1),
        at("boss", 70_000, r1),
      ]),
    ).toEqual([["r1"], ["r1"], ["r1"], ["r1"]]);
  });

  it("keeps the holder through entries that name nobody", () => {
    expect(
      holders(
        [at("start", 0, r1), at("a1", 10_000), at("a2", 40_000)],
        "playing",
      ),
    ).toEqual([["r1"], ["r1"], ["r1"], undefined]);
  });

  it("a solo history has no holder", () => {
    expect(
      holders([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 40_000),
        at("boss", 70_000),
      ]),
    ).toEqual([[], [], [], []]);
  });

  it("hands each detail row its layer's holders", () => {
    const team = {
      id: "t",
      igtMs: 100_000,
      timeline: timeline([
        at("start", 0, r1),
        at("a1", 10_000, {
          ...r1,
          relay_takes: [{ runner_id: "r2", igt_ms: 15_000 }],
        }),
        at("a2", 40_000, r2),
        at("boss", 70_000, r2),
      ]),
    };
    const gaps = selectionGaps(new Map([["t", team.timeline]]), T);
    const [column] = buildLayerDetail(1, [team], gaps, new Map());
    expect(column.rows[0].holders).toEqual(["r1", "r2"]);
  });
});

describe("selectionGaps", () => {
  // a enters layers 1 and 3 first, b enters layer 2 and the finish first.
  const a = timeline(
    [at("start", 0), at("a1", 10_000), at("a2", 50_000), at("boss", 70_000)],
    "finished",
    100_000,
  );
  const b = timeline(
    [at("start", 0), at("b1", 20_000), at("b2", 40_000), at("boss", 75_000)],
    "finished",
    95_000,
  );

  it("measures each layer against whoever of the selection entered it first", () => {
    const gaps = selectionGaps(
      new Map([
        ["a", a],
        ["b", b],
      ]),
      T,
    );
    expect(gaps.get("a")).toEqual([0, 0, 10_000, 0, 5_000]);
    expect(gaps.get("b")).toEqual([0, 10_000, 0, 5_000, 0]);
  });

  it("leaves a runner out of the layers they have not reached", () => {
    const c = timeline([at("start", 0), at("a1", 5_000)], "playing", 8_000);
    const gaps = selectionGaps(
      new Map([
        ["a", a],
        ["b", b],
        ["c", c],
      ]),
      T,
    );
    expect(gaps.get("c")).toEqual([0, 0, null, null, null]);
    expect(gaps.get("a")?.[1]).toBe(5_000);
    expect(gaps.get("a")?.[2]).toBe(10_000);
  });

  it("gives a selected runner who has not started no gap at all", () => {
    const gaps = selectionGaps(
      new Map([
        ["a", a],
        ["d", timeline([], "ready", 0)],
      ]),
      T,
    );
    expect(gaps.get("d")).toEqual([null, null, null, null, null]);
    expect(gaps.get("a")).toEqual([0, 0, 0, 0, 0]);
  });
});

describe("gapSeries", () => {
  it("draws a finisher up to the finish and marks deaths on finished layers", () => {
    const t = timeline(
      [
        at("start", 0),
        at("a1", 10_000, { deaths: 2 }),
        at("a2", 40_000),
        at("boss", 70_000),
      ],
      "finished",
      100_000,
    );
    const s = gapSeries(t, [0, 0, 6_000, 4_000, 2_000]);
    expect(s.points.map((p) => p.index)).toEqual([0, 1, 2, 3, 4]);
    expect(s.deathMarks).toEqual([{ layer: 1, count: 2, midGapMs: 3_000 }]);
    expect(s.terminus).toBe(false);
  });

  it("ends a DNF on a terminus at its deepest layer, without its open layer's deaths", () => {
    const t = timeline(
      [at("start", 0), at("a1", 10_000), at("a2", 30_000, { deaths: 4 })],
      "abandoned",
      90_000,
    );
    const s = gapSeries(t, [0, 1_000, 3_000, null, null]);
    expect(s.points.at(-1)).toEqual({ index: 2, gapMs: 3_000 });
    expect(s.deathMarks).toEqual([]);
    expect(s.terminus).toBe(true);
  });

  it("ends a disqualified runner on a terminus too", () => {
    const t = timeline(
      [at("start", 0), at("a1", 10_000)],
      "disqualified",
      20_000,
    );
    expect(gapSeries(t, [0, 0, null, null, null]).terminus).toBe(true);
  });

  it("skips a missing layer and keeps drawing past it", () => {
    const t = timeline(
      [at("start", 0), at("a2", 30_000), at("boss", 50_000)],
      "finished",
      80_000,
    );
    const s = gapSeries(t, [0, null, 2_000, 1_000, 0]);
    expect(s.points.map((p) => p.index)).toEqual([0, 2, 3, 4]);
  });
});

describe("computeFieldStats", () => {
  const run = (history: Parameters<typeof timeline>[0], status = "finished") =>
    timeline(history, status, 100_000);

  it("takes each node's best and median over the runners who left through it", () => {
    const stats = computeFieldStats([
      run([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 20_000),
        at("boss", 30_000),
      ]),
      run([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 40_000),
        at("boss", 50_000),
      ]),
      run([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 30_000),
        at("boss", 50_000),
      ]),
      run([
        at("start", 0),
        at("b1", 10_000),
        at("b2", 50_000),
        at("boss", 60_000),
      ]),
    ]);
    expect(stats.get("a1")).toMatchObject({
      bestMs: 10_000,
      medianMs: 20_000,
      count: 3,
    });
    expect(stats.get("b1")).toMatchObject({ bestMs: 40_000, count: 1 });
  });

  it("averages the two middle samples of an even count", () => {
    const stats = computeFieldStats([
      run([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 20_000),
        at("boss", 30_000),
      ]),
      run([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 40_000),
        at("boss", 50_000),
      ]),
    ]);
    expect(stats.get("a1")?.medianMs).toBe(20_000);
  });

  it("times a back-out from its entry on the node it left through", () => {
    const stats = computeFieldStats([
      run([
        at("start", 0),
        at("a1", 10_000),
        at("start", 25_000, { type: "backtrack" }),
        at("b1", 30_000),
        at("a2", 60_000),
        at("boss", 70_000),
      ]),
    ]);
    expect(stats.get("b1")?.samples).toEqual([30_000]);
    expect(stats.has("a1")).toBe(false);
  });

  it("leaves open layers and disqualified runners out of the field", () => {
    const stats = computeFieldStats([
      run([at("start", 0), at("a1", 10_000)], "playing"),
      run(
        [at("start", 0), at("a1", 5_000), at("a2", 6_000), at("boss", 7_000)],
        "disqualified",
      ),
    ]);
    expect(stats.has("a1")).toBe(false);
    expect(stats.get("start")?.samples).toEqual([10_000]);
  });
});

describe("fieldRank", () => {
  it("shares a rank between tied samples", () => {
    const stats = {
      bestMs: 10,
      medianMs: 20,
      count: 4,
      samples: [10, 20, 20, 30],
    };
    expect([10, 20, 30, 35].map((ms) => fieldRank(stats, ms))).toEqual([
      1, 2, 4, 5,
    ]);
  });
});

describe("buildLayerDetail", () => {
  // Layer 1: a and b go straight through a1, c backs out of a1 into b1, d is
  // still playing on b1. x is a field runner outside the selection.
  const runs = {
    a: {
      status: "finished",
      igtMs: 100_000,
      history: [
        at("start", 0),
        at("a1", 10_000),
        at("a2", 20_000),
        at("boss", 30_000),
      ],
    },
    b: {
      status: "finished",
      igtMs: 100_000,
      history: [
        at("start", 0),
        at("a1", 12_000, { deaths: 1 }),
        at("a2", 37_000),
        at("boss", 50_000),
      ],
    },
    c: {
      status: "finished",
      igtMs: 100_000,
      history: [
        at("start", 0),
        at("a1", 10_000),
        at("start", 25_000, { type: "backtrack" }),
        at("b1", 30_000),
        at("a2", 60_000),
        at("boss", 70_000),
      ],
    },
    d: {
      status: "playing",
      igtMs: 18_000,
      history: [at("start", 0), at("b1", 11_000)],
    },
  };
  const runners = Object.entries(runs).map(([id, r]) => ({
    id,
    status: r.status,
    igtMs: r.igtMs,
    timeline: timeline(r.history, r.status, r.igtMs),
  }));
  const gaps = selectionGaps(
    new Map(runners.map((r) => [r.id, r.timeline])),
    T,
  );
  const field = computeFieldStats([
    ...runners.map((r) => r.timeline),
    timeline([
      at("start", 0),
      at("b1", 10_000),
      at("b2", 30_000),
      at("boss", 40_000),
    ]),
  ]);
  const columns = buildLayerDetail(1, runners, gaps, field);
  const row = (id: string) =>
    columns.flatMap((c) => c.rows).find((r) => r.id === id);

  it("groups runners by the node they left through, fastest node first", () => {
    expect(columns.map((c) => c.nodeId)).toEqual(["a1", "b1"]);
    expect(columns[0].rows.map((r) => r.id)).toEqual(["a", "b"]);
    expect(columns[1].rows.map((r) => r.id)).toEqual(["c", "d"]);
  });

  it("compares each finished time with the selection's fastest, across branches", () => {
    expect(row("a")).toMatchObject({
      state: "done",
      timeMs: 10_000,
      vsBestMs: 0,
    });
    expect(row("b")).toMatchObject({
      state: "done",
      timeMs: 25_000,
      vsBestMs: 15_000,
      deaths: 1,
    });
    expect(row("c")).toMatchObject({
      state: "done",
      timeMs: 50_000,
      vsBestMs: 40_000,
    });
  });

  it("ranks a runner against the field on the node they left through", () => {
    expect(row("a")?.fieldRank).toBe(1);
    expect(row("b")?.fieldRank).toBe(2);
    // c spent 30s in b1 after the detour; x did b1 in 20s.
    expect(row("c")?.fieldRank).toBe(2);
    expect(columns[1].field).toMatchObject({ bestMs: 20_000, count: 2 });
  });

  it("names the node a runner backed out of and the detour", () => {
    expect(row("c")).toMatchObject({ backedOutOf: "a1", detourMs: 20_000 });
    expect(row("a")).toMatchObject({ backedOutOf: null, detourMs: null });
  });

  it("shows a playing runner's time so far on its layer, compared with nobody", () => {
    expect(row("d")).toMatchObject({
      state: "live",
      timeMs: 7_000,
      vsBestMs: null,
      fieldRank: null,
    });
  });

  it("gives each runner's entry gap to the first of the selection", () => {
    expect(row("a")?.entryGapMs).toBe(0);
    expect(row("b")?.entryGapMs).toBe(2_000);
    expect(row("d")?.entryGapMs).toBe(1_000);
  });

  it("calls every runner tied on the best time fastest", () => {
    const twin = { ...runners[0], id: "a-twin" };
    const [col] = buildLayerDetail(1, [runners[0], twin], gaps, field);
    expect(col.rows.map((r) => r.vsBestMs)).toEqual([0, 0]);
  });

  it("marks a runner who left the race on that layer as out", () => {
    const quit = {
      id: "q",
      status: "abandoned",
      igtMs: 90_000,
      timeline: timeline(
        [at("start", 0), at("a1", 10_000)],
        "abandoned",
        90_000,
      ),
    };
    const [col] = buildLayerDetail(
      1,
      [quit],
      new Map([["q", [0, 0, null, null, null]]]),
      field,
    );
    expect(col.rows[0]).toMatchObject({
      state: "out",
      timeMs: null,
      vsBestMs: null,
    });
  });

  it("shows no time on a layer whose exit the history missed", () => {
    const holed = {
      id: "h",
      status: "finished",
      igtMs: 90_000,
      timeline: timeline(
        [at("start", 0), at("a1", 10_000), at("boss", 50_000)],
        "finished",
        90_000,
      ),
    };
    const [col] = buildLayerDetail(1, [holed], new Map(), field);
    expect(col.rows[0]).toMatchObject({ state: "unknown", timeMs: null });
  });

  it("lists nobody on a layer no selected runner reached", () => {
    expect(buildLayerDetail(3, [runners[3]], gaps, field)).toEqual([]);
  });
});

describe("gateXs", () => {
  it("puts each layer's entry halfway between columns, even unevenly spaced", () => {
    expect(gateXs([90, 190, 340])).toEqual([40, 140, 265, 415]);
  });

  it("falls back to the default column spacing for a single layer", () => {
    expect(gateXs([90])).toEqual([40, 140]);
  });
});

describe("layerAtX", () => {
  const gates = [40, 140, 265, 415];

  it("finds the column between two gates, the left gate included", () => {
    expect(layerAtX(40, gates)).toBe(0);
    expect(layerAtX(139.9, gates)).toBe(0);
    expect(layerAtX(140, gates)).toBe(1);
    expect(layerAtX(414, gates)).toBe(2);
  });

  it("finds no column outside the chart", () => {
    expect(layerAtX(39, gates)).toBeNull();
    expect(layerAtX(415, gates)).toBeNull();
  });
});

describe("gapTicks", () => {
  it("keeps a one minute range when nobody is behind", () => {
    expect(gapTicks(0)).toEqual({ stepMs: 60_000, topMs: 60_000 });
  });

  it("rounds the top up to a step", () => {
    expect(gapTicks(61_000)).toEqual({ stepMs: 60_000, topMs: 120_000 });
    expect(gapTicks(300_000)).toEqual({ stepMs: 60_000, topMs: 300_000 });
  });

  it("widens the step to keep at most five intervals", () => {
    expect(gapTicks(301_000)).toEqual({ stepMs: 120_000, topMs: 360_000 });
    expect(gapTicks(3 * 3_600_000)).toEqual({
      stepMs: 3_600_000,
      topMs: 3 * 3_600_000,
    });
  });

  it("stays on hour steps past five hours", () => {
    expect(gapTicks(6 * 3_600_000)).toEqual({
      stepMs: 3_600_000,
      topMs: 6 * 3_600_000,
    });
  });
});

describe("stepLayer", () => {
  it("starts from an end when nothing is pinned", () => {
    expect(stepLayer(null, 1, 30)).toBe(0);
    expect(stepLayer(null, -1, 30)).toBe(29);
  });

  it("stops at the first and last layers", () => {
    expect(stepLayer(0, -1, 30)).toBe(0);
    expect(stepLayer(29, 1, 30)).toBe(29);
    expect(stepLayer(12, 1, 30)).toBe(13);
  });
});

describe("rolled-back IGT (a backup restore sets the clock back)", () => {
  it("leaves no time on a layer whose next arrival reads earlier", () => {
    const t = timeline([
      at("start", 0),
      at("a1", 30_000),
      at("a2", 25_000),
      at("boss", 60_000),
    ]);
    expect(t.layers[1]).toMatchObject({
      timeOnLayerMs: null,
      timeThroughNodeMs: null,
    });
    expect(t.layers[2]?.timeOnLayerMs).toBe(35_000);
  });

  it("never lets a negative time become the field's best", () => {
    const stats = computeFieldStats([
      timeline([
        at("start", 0),
        at("a1", 30_000),
        at("a2", 25_000),
        at("boss", 60_000),
      ]),
      timeline([
        at("start", 0),
        at("a1", 10_000),
        at("a2", 40_000),
        at("boss", 60_000),
      ]),
    ]);
    expect(stats.get("a1")?.samples).toEqual([30_000]);
  });

  it("names a back-out without a detour time when the clock went back during it", () => {
    const rolled = {
      id: "r",
      status: "finished",
      igtMs: 100_000,
      timeline: timeline([
        at("start", 0),
        at("a1", 30_000),
        at("start", 31_000, { type: "backtrack" }),
        at("b1", 20_000),
        at("a2", 50_000),
        at("boss", 60_000),
      ]),
    };
    const [col] = buildLayerDetail(1, [rolled], new Map(), new Map());
    expect(col.rows[0]).toMatchObject({ backedOutOf: "a1", detourMs: null });
  });
});

describe("buildLayerDetail with a finisher missing its last layers", () => {
  it("shows the deepest recorded layer as unknown, not as a DNF", () => {
    const finisher = {
      id: "f",
      status: "finished",
      igtMs: 100_000,
      timeline: timeline(
        [at("start", 0), at("a1", 10_000), at("a2", 40_000)],
        "finished",
        100_000,
      ),
    };
    const [col] = buildLayerDetail(2, [finisher], new Map(), new Map());
    expect(col.rows[0]).toMatchObject({ state: "unknown", timeMs: null });
  });
});

describe("chartKey", () => {
  it("consumes Escape while a depth is pinned, to release it", () => {
    expect(chartKey("Escape", 6, 6, 30)).toEqual({ pin: null });
  });

  it("lets Escape through when nothing is pinned, so it clears the selection", () => {
    expect(chartKey("Escape", null, 12, 30)).toBeNull();
  });

  it("moves the pin with the arrows, from the shown depth when none is pinned", () => {
    expect(chartKey("ArrowRight", 6, 6, 30)).toEqual({ pin: 7 });
    expect(chartKey("ArrowLeft", null, 12, 30)).toEqual({ pin: 11 });
  });

  it("ignores other keys", () => {
    expect(chartKey("Enter", 6, 6, 30)).toBeNull();
  });
});

describe("buildTimelines", () => {
  const history = [at("start", 0), at("a1", 10_000), at("a2", 30_000)];

  it("hands back a runner's timeline while its history and status hold", () => {
    const run = {
      id: "a",
      zone_history: history,
      status: "playing",
      igt_ms: 40_000,
    };
    const first = buildTimelines([run], NODE_LAYERS, T).get("a");
    // A live IGT tick changes nothing the timeline reads.
    const second = buildTimelines(
      [{ ...run, igt_ms: 41_000 }],
      NODE_LAYERS,
      T,
    ).get("a");
    expect(second).toBe(first);
  });

  it("rebuilds it on a new history or a status change", () => {
    const run = {
      id: "a",
      zone_history: history,
      status: "playing",
      igt_ms: 40_000,
    };
    const first = buildTimelines([run], NODE_LAYERS, T).get("a");
    const moved = buildTimelines(
      [{ ...run, zone_history: [...history, at("boss", 50_000)] }],
      NODE_LAYERS,
      T,
    ).get("a");
    const quit = buildTimelines(
      [{ ...run, status: "abandoned" }],
      NODE_LAYERS,
      T,
    ).get("a");
    expect(moved).not.toBe(first);
    expect(moved?.deepestLayer).toBe(3);
    expect(quit).not.toBe(first);
    expect(quit?.status).toBe("abandoned");
  });

  it("rebuilds it on a corrected finish time", () => {
    const done = [...history, at("boss", 50_000)];
    const run = {
      id: "a",
      zone_history: done,
      status: "finished",
      igt_ms: 80_000,
    };
    const first = buildTimelines([run], NODE_LAYERS, T).get("a");
    const later = buildTimelines(
      [{ ...run, igt_ms: 90_000 }],
      NODE_LAYERS,
      T,
    ).get("a");
    expect(first?.layers[3]?.timeOnLayerMs).toBe(30_000);
    expect(later?.layers[3]?.timeOnLayerMs).toBe(40_000);
  });

  it("rebuilds it for a new graph", () => {
    const run = {
      id: "a",
      zone_history: history,
      status: "playing",
      igt_ms: 40_000,
    };
    const first = buildTimelines([run], NODE_LAYERS, T).get("a");
    const regraphed = buildTimelines([run], new Map(NODE_LAYERS), T).get("a");
    expect(regraphed).not.toBe(first);
  });
});

describe("boss kill times", () => {
  // The boss node is on layer 3; kill times are measured from the first
  // entry on it in the whole history.
  const killRun = (kill: number | null, extra: ZoneHistoryEntry[] = []) =>
    [
      at("start", 0),
      at("a1", 5_000),
      at("a2", 8_000),
      at("boss", 10_000),
      at("start", 12_000, { type: "backtrack" }),
      at("boss", 20_000, kill === null ? {} : { boss_kill_igt_ms: kill }),
      ...extra,
    ] as ZoneHistoryEntry[];

  it("runs a kill time from the first entry on the node to the kill", () => {
    const t = timeline([...killRun(70_000), at("a1", 90_000)]);
    expect(t.layers[3]?.kills).toEqual([{ nodeId: "boss", killMs: 60_000 }]);
    expect(t.layers[1]?.kills).toEqual([]);
  });

  it("calls a kill below its first entry unknown", () => {
    const t = timeline(killRun(4_000));
    expect(t.layers[3]?.kills).toEqual([{ nodeId: "boss", killMs: null }]);
  });

  // a1 (layer 1) left unbeaten for a2 (layer 2), then killed after coming
  // back: the server stamps the kill on the re-entry, inside layer 2's window.
  const leaveAndReturn = [
    at("start", 0),
    at("a1", 10_000),
    at("a2", 30_000),
    at("a1", 40_000, { boss_kill_igt_ms: 55_000 }),
    at("a2", 60_000),
  ];

  it("times a kill after a return from a deeper layer from the first entry", () => {
    const t = timeline(leaveAndReturn, "playing");
    expect(t.layers[1]?.kills).toEqual([{ nodeId: "a1", killMs: 45_000 }]);
  });

  it("never puts a shallower node's kill in a deeper layer's visit", () => {
    const t = timeline(leaveAndReturn, "playing");
    expect(t.layers[2]?.kills).toEqual([]);
    // The re-entry's 15 s is no record in the field's kill times.
    expect(computeKillStats([t], new Set(["a1"])).get("a1")?.samples).toEqual([
      45_000,
    ]);
  });

  it("skips disqualified runs and null kills in the kill stats", () => {
    const stats = computeKillStats(
      [
        timeline(killRun(70_000)),
        timeline(killRun(40_000)),
        timeline(killRun(4_000)),
        timeline(killRun(20_000), "disqualified"),
        timeline(killRun(null)),
      ],
      new Set(["boss"]),
    );
    expect(stats.get("boss")).toMatchObject({
      bestMs: 30_000,
      medianMs: 45_000,
      count: 2,
      samples: [30_000, 60_000],
    });
    expect(computeKillStats([timeline(killRun(70_000))], new Set())).toEqual(
      new Map(),
    );
  });

  describe("in the layer detail", () => {
    const runner = (
      id: string,
      history: ZoneHistoryEntry[],
      status = "playing",
      igtMs = 50_000,
    ) => ({ id, igtMs, timeline: timeline(history, status, igtMs) });
    // Layer 1 has two exit nodes: a1 (boss-like node with kills) and b1.
    const hist = (node: string, kill?: number) => [
      at("start", 0),
      at(node, 10_000, kill === undefined ? {} : { boss_kill_igt_ms: kill }),
      at("a2", 100_000),
    ];
    const runners = [
      runner("fast", hist("a1", 40_000), "finished"),
      runner("slow", hist("a1", 70_000), "finished"),
      runner("other", hist("b1", 25_000), "finished"),
      runner("hole", hist("a1"), "finished"),
    ];
    const gaps = selectionGaps(
      new Map(runners.map((r) => [r.id, r.timeline])),
      T,
    );
    const depthField = computeFieldStats(runners.map((r) => r.timeline));
    const killField = computeKillStats(
      runners.map((r) => r.timeline),
      new Set(["a1"]),
    );

    it("compares kill times across the depth's kill columns", () => {
      // b1 is a kill node too: other's 15 s kill there is the depth's best.
      const bothKills = computeKillStats(
        runners.map((r) => r.timeline),
        new Set(["a1", "b1"]),
      );
      const cols = buildLayerDetail(1, runners, gaps, depthField, bothKills);
      const a1 = cols.find((c) => c.nodeId === "a1")!;
      const b1 = cols.find((c) => c.nodeId === "b1")!;
      expect(a1.metric).toBe("kill");
      expect(a1.rows.map((r) => [r.id, r.state, r.timeMs, r.vsBestMs])).toEqual(
        [
          ["fast", "done", 30_000, 15_000],
          ["slow", "done", 60_000, 45_000],
          ["hole", "unknown", null, null],
        ],
      );
      // The field rank stays the kill's rank on its own boss.
      expect(a1.rows[1].fieldRank).toBe(2);
      expect(b1.metric).toBe("kill");
      expect(b1.rows.map((r) => [r.id, r.state, r.timeMs, r.vsBestMs])).toEqual(
        [["other", "done", 15_000, 0]],
      );
    });

    it("never compares a kill time to a depth time", () => {
      // quick's 15 s on b1 (no kill node here) beats every kill of a1.
      const quick = runner(
        "quick",
        [at("start", 0), at("b1", 10_000), at("a2", 25_000)],
        "finished",
      );
      const all = [...runners, quick];
      const cols = buildLayerDetail(1, all, new Map(), depthField, killField);
      const a1 = cols.find((c) => c.nodeId === "a1")!;
      const b1 = cols.find((c) => c.nodeId === "b1")!;
      expect(a1.metric).toBe("kill");
      expect(a1.field).toBe(killField.get("a1"));
      expect(a1.rows.map((r) => [r.id, r.vsBestMs])).toEqual([
        ["fast", 0],
        ["slow", 30_000],
        ["hole", null],
      ]);
      // b1 keeps the depth times' reference: quick's 15 s on the depth.
      expect(b1.metric).toBe("depth");
      expect(b1.rows.map((r) => [r.id, r.timeMs, r.vsBestMs])).toEqual([
        ["quick", 15_000, 0],
        ["other", 90_000, 75_000],
      ]);
      expect(b1).toEqual(
        buildLayerDetail(1, all, new Map(), depthField).find(
          (c) => c.nodeId === "b1",
        ),
      );
    });

    it("keeps a depth column on the depth times of every runner", () => {
      // brisk: a 30 s kill on a1 and a 40 s depth time, the depth's best.
      const brisk = runner(
        "brisk",
        [
          at("start", 0),
          at("a1", 10_000, { boss_kill_igt_ms: 40_000 }),
          at("a2", 50_000),
        ],
        "finished",
      );
      const cols = buildLayerDetail(
        1,
        [...runners, brisk],
        new Map(),
        depthField,
        killField,
      );
      const b1 = cols.find((c) => c.nodeId === "b1")!;
      // Not 60 s (against brisk's kill), not 0 (b1's runners alone).
      expect(b1.rows.map((r) => [r.id, r.vsBestMs])).toEqual([
        ["other", 50_000],
      ]);
    });

    it("shows a runner resting after the kill with the kill time", () => {
      const resting = runner("rest", [
        at("start", 0),
        at("a1", 10_000, { boss_kill_igt_ms: 45_000 }),
      ]);
      const [col] = buildLayerDetail(
        1,
        [resting],
        new Map(),
        depthField,
        killField,
      );
      expect(col.rows[0]).toMatchObject({ state: "done", timeMs: 35_000 });
    });

    it("shows a runner still fighting the time since the first entry", () => {
      const fighting = runner("fight", [at("start", 0), at("a1", 20_000)]);
      const [col] = buildLayerDetail(
        1,
        [fighting],
        new Map(),
        depthField,
        killField,
      );
      expect(col.rows[0]).toMatchObject({ state: "live", timeMs: 30_000 });
    });

    it("puts rows without a kill after, and an out runner reads out", () => {
      const quit = runner(
        "quit",
        [at("start", 0), at("a1", 20_000)],
        "abandoned",
      );
      const fighting = runner("fight", [at("start", 0), at("a1", 20_000)]);
      const cols = buildLayerDetail(
        1,
        [quit, fighting, runners[0]],
        new Map(),
        depthField,
        killField,
      );
      expect(cols[0].rows.map((r) => [r.id, r.state])).toEqual([
        ["fast", "done"],
        ["fight", "live"],
        ["quit", "out"],
      ]);
    });

    it("keeps the depth mode's column order", () => {
      // other is the fastest depth column (b1 first), whatever the kills.
      const depth = buildLayerDetail(1, runners, gaps, depthField);
      const kill = buildLayerDetail(1, runners, gaps, depthField, killField);
      expect(kill.map((c) => c.nodeId)).toEqual(depth.map((c) => c.nodeId));
    });

    it("leaves the detail unchanged without a kill field", () => {
      const cols = buildLayerDetail(1, runners, gaps, depthField);
      expect(cols.every((c) => c.metric === "depth")).toBe(true);
      expect(buildLayerDetail(1, runners, gaps, depthField, null)).toEqual(
        cols,
      );
    });
  });
});

describe("swapMarks", () => {
  const names = new Map([
    ["r1", "Alice"],
    ["r2", "Bob"],
  ]);
  const swapping = (status: string) =>
    timeline(
      [
        at("start", 0, { runner_id: "r1" }),
        at("a1", 10_000, {
          runner_id: "r1",
          relay_takes: [{ runner_id: "r2", igt_ms: 15_000 }],
        }),
        at("a2", 40_000, { runner_id: "r2" }),
        at("boss", 70_000, {
          runner_id: "r2",
          relay_takes: [
            { runner_id: "r1", igt_ms: 80_000 },
            { runner_id: "ghost", igt_ms: 85_000 },
            { runner_id: "r2", igt_ms: 90_000 },
          ],
        }),
      ],
      status,
    );

  it("marks each layer with a swap on its segment middle, its handoffs in order", () => {
    expect(
      swapMarks(swapping("finished"), [0, 1000, 2000, 4000, 5000], names),
    ).toEqual([
      { layer: 1, gapMs: 1500, open: false, labels: ["Alice → Bob"] },
      {
        layer: 3,
        gapMs: 4500,
        open: false,
        labels: ["Bob → Alice", "Alice → Bob"],
      },
    ]);
  });

  it("puts an open layer's mark on the line's end, at its entry", () => {
    expect(
      swapMarks(swapping("playing"), [0, 1000, 2000, 4000, null], names).at(-1),
    ).toEqual({
      layer: 3,
      gapMs: 4000,
      open: true,
      labels: ["Bob → Alice", "Alice → Bob"],
    });
  });

  it("no mark without names, on a layer without a gap, or where strangers alone changed hands", () => {
    expect(
      swapMarks(swapping("finished"), [0, 1000, 2000, 4000, 5000], new Map()),
    ).toEqual([]);
    expect(
      swapMarks(swapping("finished"), [0, null, 2000, null, null], names),
    ).toEqual([]);
    const stranger = timeline([
      at("start", 0, { runner_id: "r1" }),
      at("a1", 10_000, {
        runner_id: "r1",
        relay_takes: [
          { runner_id: "ghost", igt_ms: 12_000 },
          { runner_id: "r1", igt_ms: 13_000 },
        ],
      }),
    ]);
    expect(swapMarks(stranger, [0, 1000, 2000, null, null], names)).toEqual([]);
  });
});
