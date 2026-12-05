import { describe, expect, it } from "vitest";
import {
  buildObsCollection,
  duelPairs,
  holeRelative,
  type ObsDuel,
  type ObsExportInput,
  type ObsRunner,
} from "../cast/obs";
import { pierceableHoles, sceneLayout, type CastSceneId } from "../cast/layout";

type Obj = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

const runner = (username: string, name = username): ObsRunner => ({
  username,
  name,
});
const four = [runner("alice"), runner("bob"), runner("cleo"), runner("dan")];
const url = {
  cams: 2,
  raceId: "r1",
  casters: ["ann", null] as [string | null, string | null],
  delayS: 5,
  event: "season-one",
};

function input(over: Partial<ObsExportInput> = {}): ObsExportInput {
  return {
    origin: "https://speedfog.racing",
    collectionName: "Group G",
    seats: four,
    fieldSize: 4,
    url,
    includeEvening: true,
    ...over,
  };
}

const sourcesOf = (c: Obj): Obj[] => c.sources;
const scenesOf = (c: Obj): Obj[] =>
  sourcesOf(c).filter((s) => s.id === "scene");
const byName = (c: Obj, name: string): Obj => {
  const s = sourcesOf(c).find((x) => x.name === name);
  if (!s) throw new Error(`no source ${name}`);
  return s;
};

/** The layout id a scene was built from, read off its plate's URL. */
function sceneKind(
  c: Obj,
  scene: Obj,
): { id: CastSceneId; focus?: number } | null {
  const items: Obj[] = scene.settings.items;
  if (items.length === 0) return null;
  const top = items[items.length - 1];
  const plate = sourcesOf(c).find((s) => s.uuid === top.source_uuid);
  if (!plate || plate.id !== "browser_source") return null;
  const u = new URL(plate.settings.url);
  const id = u.pathname.split("/").pop() as CastSceneId;
  const focus = u.searchParams.get("focus");
  return { id, focus: focus ? Number(focus) : undefined };
}

describe("buildObsCollection", () => {
  it("every item references a source that exists", () => {
    const c = buildObsCollection(input());
    const uuids = new Set(sourcesOf(c).map((s) => s.uuid));
    for (const s of scenesOf(c)) {
      for (const it of s.settings.items)
        expect(uuids.has(it.source_uuid)).toBe(true);
    }
  });

  it("source names and uuids are unique", () => {
    const c = buildObsCollection(input());
    const names = sourcesOf(c).map((s) => s.name);
    const uuids = sourcesOf(c).map((s) => s.uuid);
    expect(new Set(names).size).toBe(names.length);
    expect(new Set(uuids).size).toBe(uuids.length);
    for (const u of uuids)
      expect(u).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
      );
  });

  it("every pierced hole holds exactly one item with its rect", () => {
    for (const seats of [four, [runner("alice"), null, runner("cleo"), null]]) {
      const c = buildObsCollection(input({ seats }));
      for (const s of scenesOf(c)) {
        const kind = sceneKind(c, s);
        if (!kind) continue;
        const holes = pierceableHoles(
          sceneLayout(kind.id, { cams: 2, focus: kind.focus }).holes,
          kind.id === "duel"
            ? [1, 2]
            : seats.flatMap((r, i) => (r ? [i + 1] : [])),
        );
        const holeItems = s.settings.items.filter(
          (it: Obj) => it.bounds_type === 3,
        );
        expect(holeItems).toHaveLength(holes.length);
        for (const h of holes) {
          const match = holeItems.filter(
            (it: Obj) =>
              it.pos.x === h.x &&
              it.pos.y === h.y &&
              it.bounds.x === h.w &&
              it.bounds.y === h.h,
          );
          expect(match).toHaveLength(1);
          expect(match[0].bounds_crop).toBe(true);
        }
      }
      expect(
        byName(c, "Metro").settings.items.filter(
          (it: Obj) => it.bounds_type === 3,
        ),
      ).toHaveLength(2);
    }
  });

  it("OBS controls the audio of every browser source", () => {
    const c = buildObsCollection(input());
    const browsers = sourcesOf(c).filter((s) => s.id === "browser_source");
    expect(browsers.length).toBeGreaterThan(0);
    for (const s of browsers) {
      expect(s.settings.reroute_audio).toBe(true);
      expect(s.muted).toBe(true);
    }
  });

  it("the plate is each cast scene's top item and Audio its bottom one", () => {
    const c = buildObsCollection(input());
    const castScenes = scenesOf(c).filter((s) => sceneKind(c, s));
    // The four evening scenes, quad, a focus per seat, six duels, metro
    // and browser.
    expect(castScenes.length).toBe(4 + 1 + 4 + 6 + 1 + 1);
    for (const s of castScenes) {
      const items: Obj[] = s.settings.items;
      expect(items[0].name).toBe("Audio");
      const plate = byName(c, `${s.name} plate`);
      expect(items[items.length - 1].source_uuid).toBe(plate.uuid);
      expect(plate.muted).toBe(true);
      expect(plate.volume).toBe(0);
      expect(plate.private_settings.mixer_hidden).toBe(true);
    }
  });

  it("relative coordinates match OBS's own", () => {
    const a = holeRelative({ x: 248, y: 16, w: 1, h: 1 });
    expect(a.pos_rel.x).toBeCloseTo(-1.3185185194015503, 6);
    expect(a.pos_rel.y).toBeCloseTo(-0.970370352268219, 6);
    expect(a.bounds_rel.x).toBeCloseTo(0.0018518518190830946, 6);
    expect(a.bounds_rel.y).toBeCloseTo(0.0018518518190830946, 6);
    const b = holeRelative({ x: 968, y: 428, w: 1, h: 1 });
    expect(b.pos_rel.x).toBeCloseTo(0.014814814552664757, 6);
    expect(b.pos_rel.y).toBeCloseTo(-0.2074074149131775, 6);
  });

  it("every seat is explicit in the plate URLs", () => {
    const c = buildObsCollection(
      input({ seats: [runner("alice"), runner("bob"), null, null] }),
    );
    expect(byName(c, "Quad plate").settings.url).toContain(
      "p1=alice&p2=bob&p3=-&p4=-",
    );
    const quad = byName(c, "Quad");
    const povItems = quad.settings.items.filter((it: Obj) =>
      it.name.startsWith("POV "),
    );
    expect(povItems.map((it: Obj) => it.name)).toEqual([
      "POV alice",
      "POV bob",
    ]);
  });

  it("a match collection names no race", () => {
    const c = buildObsCollection(
      input({
        url: {
          ...url,
          stageKeyed: true,
          eventSlug: "season-one",
          stageKey: "group_g",
        },
      }),
    );
    for (const s of sourcesOf(c)) {
      if (s.id !== "browser_source" || !s.name.endsWith(" plate")) continue;
      expect(s.settings.url).not.toContain("r1");
      expect(
        new URL(s.settings.url).pathname.startsWith(
          "/overlay/cast/event/season-one/group_g/",
        ),
      ).toBe(true);
    }
  });

  // OBS opens on the first scene: the broadcast opens on the intro, and the
  // evening's own scenes stay together ahead of the race scenes.
  it("the evening scenes open the file only when included, and current_scene follows", () => {
    const withEvening: Obj = buildObsCollection(
      input({
        url: { ...url, eventSlug: "season-one", stageKey: "group_g" },
      }),
    );
    expect(withEvening.scene_order.slice(0, 5).map((s: Obj) => s.name)).toEqual(
      ["Intro", "Talk", "Pause", "End", "Quad"],
    );
    expect(withEvening.current_scene).toBe("Intro");
    expect(withEvening.current_program_scene).toBe("Intro");
    expect(byName(withEvening, "Pause plate").settings.url).toBe(
      "https://speedfog.racing/overlay/cast/event/season-one/group_g/pause",
    );
    const without: Obj = buildObsCollection(input({ includeEvening: false }));
    expect(without.scene_order[0].name).toBe("Quad");
    expect(without.current_scene).toBe("Quad");
    for (const name of ["Intro", "Talk", "Pause", "End"]) {
      expect(scenesOf(without).some((s) => s.name === name)).toBe(false);
    }
  });

  // A race outside any event has its own evening scenes: the file opens on
  // them with no stage, the talk carrying the co-brand, the cams and the
  // delay like the race scenes, and its two cam holes.
  it("puts a race's own evening scenes in the file when no stage is chosen", () => {
    const c: Obj = buildObsCollection(input());
    expect(byName(c, "Talk plate").settings.url).toBe(
      "https://speedfog.racing/overlay/cast/race/r1/talk?c1=ann&event=season-one&cams=2&delay=5",
    );
    const talk = scenesOf(c).find((s) => s.name === "Talk")!;
    const names = talk.settings.items.map(
      (i: Obj) => sourcesOf(c).find((s) => s.uuid === i.source_uuid)?.name,
    );
    expect(names).toEqual(["Audio", "Cam 1", "Cam 2", "Talk plate"]);
  });

  it("the same input builds the same file", () => {
    expect(buildObsCollection(input())).toEqual(buildObsCollection(input()));
  });

  it("colliding display names fall back to usernames", () => {
    const c = buildObsCollection(
      input({
        seats: [runner("ana_a", "Ana"), runner("ana_b", "ana"), null, null],
      }),
    );
    const names = sourcesOf(c).map((s) => s.name);
    expect(names).toContain("POV ana_a");
    expect(names).toContain("POV ana_b");
    expect(names).toContain("Focus: ana_a");
  });

  // The guard against the wrong runner under a hole: whatever the seating,
  // the POV source under hole pov<n> plays the runner the plate names p<n>.
  it("the runner under each POV hole is the plate's own seat", () => {
    const gapped = [runner("alice"), null, runner("cleo"), null];
    for (const over of [
      {},
      { seats: gapped, fieldSize: 2 },
      { fieldSize: 6, duelSeats: [runner("cleo"), runner("alice")] },
    ] as Partial<ObsExportInput>[]) {
      const c = buildObsCollection(input(over));
      let povHoles = 0;
      for (const s of scenesOf(c)) {
        const kind = sceneKind(c, s);
        if (!kind) continue;
        const plate = new URL(byName(c, `${s.name} plate`).settings.url);
        const holes = sceneLayout(kind.id, {
          cams: 2,
          focus: kind.focus,
        }).holes;
        for (const it of s.settings.items as Obj[]) {
          if (!it.name.startsWith("POV ")) continue;
          const hole = holes.find(
            (h) =>
              h.x === it.pos.x &&
              h.y === it.pos.y &&
              h.w === it.bounds.x &&
              h.h === it.bounds.y,
          )!;
          const pov = sourcesOf(c).find((x) => x.uuid === it.source_uuid)!;
          const channel = new URL(pov.settings.url).searchParams.get("channel");
          expect(channel).toBe(plate.searchParams.get(`p${hole.id.slice(3)}`));
          povHoles += 1;
        }
      }
      expect(povHoles).toBeGreaterThan(0);
    }
    // The gapped field's one duel seats slots 1 and 3.
    const c = buildObsCollection(input({ seats: gapped, fieldSize: 2 }));
    expect(byName(c, "Duel: alice vs cleo plate").settings.url).toContain(
      "p1=alice&p2=cleo",
    );
  });

  it("above four runners, the one duel is the duel holes' pair", () => {
    const c: Obj = buildObsCollection(
      input({ fieldSize: 6, duelSeats: [runner("cleo"), runner("alice")] }),
    );
    const duels = c.scene_order
      .map((s: Obj) => s.name)
      .filter((n: string) => n.startsWith("Duel"));
    expect(duels).toEqual(["Duel: cleo vs alice"]);
    expect(byName(c, "Duel: cleo vs alice plate").settings.url).toContain(
      "p1=cleo&p2=alice",
    );
  });

  it("scene_order lists every scene exactly once", () => {
    for (const over of [
      {},
      { includeEvening: false, url: { ...url, cams: 0 } },
    ] as Partial<ObsExportInput>[]) {
      const c: Obj = buildObsCollection(input(over));
      const order = c.scene_order.map((s: Obj) => s.name);
      expect(new Set(order).size).toBe(order.length);
      expect(new Set(order)).toEqual(new Set(scenesOf(c).map((s) => s.name)));
    }
  });

  // OBS keys its sources by name: a second source under a taken name would
  // be dropped, and a scene could end up listing someone else's video.
  it("refuses to name two sources alike", () => {
    expect(() =>
      buildObsCollection(
        input({ seats: [runner("a1", "Ana"), runner("a2", "Ana plate")] }),
      ),
    ).toThrow(/Focus: Ana plate/);
  });

  it("a race with no runner still exports", () => {
    const c: Obj = buildObsCollection(
      input({ seats: [null, null, null, null], fieldSize: 0 }),
    );
    expect(sourcesOf(c).some((s) => s.name.startsWith("POV "))).toBe(false);
    expect(byName(c, "Quad plate").settings.url).toContain(
      "p1=-&p2=-&p3=-&p4=-",
    );
    expect(
      c.scene_order
        .map((s: Obj) => s.name)
        .filter((n: string) => /^(Focus|Duel)/.test(n)),
    ).toEqual([]);
  });

  // A caster who maps scene names on a control deck needs every file to
  // name its scenes alike, whoever races and whatever their names.
  it("position names keep the scene names from one field to the next", () => {
    const sceneNames = (over: Partial<ObsExportInput>) =>
      (
        buildObsCollection(input({ ...over, positionNames: true })) as Obj
      ).scene_order
        .map((s: Obj) => s.name)
        .filter((n: string) => /^(Focus|Duel)/.test(n));
    const other = [
      runner("x1", "Ana"),
      runner("x2", "Ana"),
      runner("x3"),
      runner("x4"),
    ];
    expect(sceneNames({})).toEqual(sceneNames({ seats: other }));
    expect(sceneNames({})).toEqual([
      "Focus: 1",
      "Focus: 2",
      "Focus: 3",
      "Focus: 4",
      "Duel: 1 vs 2",
      "Duel: 1 vs 3",
      "Duel: 1 vs 4",
      "Duel: 2 vs 3",
      "Duel: 2 vs 4",
      "Duel: 3 vs 4",
    ]);
    // An empty seat keeps the others' numbers.
    expect(
      sceneNames({
        seats: [runner("alice"), null, runner("cleo"), null],
        fieldSize: 2,
      }),
    ).toEqual(["Focus: 1", "Focus: 3", "Duel: 1 vs 3"]);
    // Above four, the one duel is 1 vs 2 whoever its holes seat.
    expect(
      sceneNames({
        fieldSize: 6,
        duelSeats: [runner("cleo"), runner("alice")],
      }),
    ).toEqual(["Focus: 1", "Focus: 2", "Focus: 3", "Focus: 4", "Duel: 1 vs 2"]);
  });

  it("position names leave the sources and plates on the runners", () => {
    const c = buildObsCollection(
      input({
        positionNames: true,
        fieldSize: 6,
        duelSeats: [runner("cleo"), runner("alice")],
      }),
    );
    expect(byName(c, "Focus: 3 plate").settings.url).toContain(
      "p1=alice&p2=bob&p3=cleo&p4=dan",
    );
    expect(byName(c, "Focus: 3 plate").settings.url).toContain("focus=3");
    expect(byName(c, "Duel: 1 vs 2 plate").settings.url).toContain(
      "p1=cleo&p2=alice",
    );
    const duel = byName(c, "Duel: 1 vs 2").settings.items.map(
      (it: Obj) => it.name,
    );
    expect(duel).toContain("POV cleo");
    expect(duel).toContain("POV alice");
  });

  it("names keep spaces and accents", () => {
    const c = buildObsCollection(
      input({
        seats: [runner("elodie_r", "Élodie R"), null, null, null],
        url: { ...url, casters: ["ann marie", null] },
      }),
    );
    expect(sourcesOf(c).map((s) => s.name)).toContain("Focus: Élodie R");
    const u = new URL(byName(c, "Quad plate").settings.url);
    expect(u.searchParams.get("p1")).toBe("elodie_r");
    expect(byName(c, "Quad plate").settings.url).toContain("c1=ann%20marie");
  });
});

describe("duelPairs", () => {
  const seat = (n: number) => four.map((r, i) => (i < n ? r : null));
  const logins = (pairs: ObsDuel[]) =>
    pairs.map(({ runners: [a, b] }) => `${a.username}-${b.username}`);
  const positions = (pairs: ObsDuel[]) =>
    pairs.map(({ positions: [a, b] }) => `${a}-${b}`);
  it("covers every pair up to four runners", () => {
    expect(logins(duelPairs(seat(4), 4))).toEqual([
      "alice-bob",
      "alice-cleo",
      "alice-dan",
      "bob-cleo",
      "bob-dan",
      "cleo-dan",
    ]);
    expect(duelPairs(seat(3), 3)).toHaveLength(3);
    expect(duelPairs(seat(2), 2)).toHaveLength(1);
    expect(duelPairs(seat(1), 1)).toHaveLength(0);
  });
  it("numbers each pair by its runners' seats up to four", () => {
    const gapped = [null, four[1], null, four[3]];
    expect(logins(duelPairs(gapped, 2))).toEqual(["bob-dan"]);
    expect(positions(duelPairs(gapped, 2))).toEqual(["2-4"]);
  });
  // Above four, the duel holes resolve over POV 1 and 2's pins alone, so a
  // runner pinned in POV 3 can auto-fill POV 1: the pair is given as such.
  it("keeps only the duel holes' pair above four", () => {
    expect(logins(duelPairs(seat(4), 6, [four[2], four[0]]))).toEqual([
      "cleo-alice",
    ]);
    expect(positions(duelPairs(seat(4), 6, [four[2], four[0]]))).toEqual([
      "1-2",
    ]);
    expect(duelPairs(seat(4), 6, [null, four[1]])).toEqual([]);
    expect(logins(duelPairs(seat(4), 6))).toEqual(["alice-bob"]);
  });
});

describe("buildObsCollection: relay race", () => {
  const team = (key: string, name: string) => runner(`team-${key}`, name);
  const teams = [
    team("aaaaaaaa", "Alpha"),
    team("bbbbbbbb", "Beta"),
    team("cccccccc", "Gamma"),
    team("dddddddd", "Delta"),
  ];
  const relay = () =>
    buildObsCollection(
      input({ seats: teams, fieldSize: 4, relay: true, includeEvening: false }),
    );
  const povSources = (c: Obj) =>
    sourcesOf(c).filter(
      (s) => s.id === "browser_source" && s.name.startsWith("POV "),
    );
  const sourceUnder = (c: Obj, scene: Obj, holeId: string) => {
    const hole = sceneLayout("duel").holes.find((h) => h.id === holeId)!;
    const it = scene.settings.items.find(
      (i: Obj) => i.pos.x === hole.x && i.pos.y === hole.y,
    );
    return sourcesOf(c).find((s) => s.uuid === it.source_uuid)!;
  };

  it("opens the race scenes on the teams scene", () => {
    const names = scenesOf(relay()).map((s) => s.name);
    expect(names.slice(0, 6)).toEqual([
      "Teams",
      "Quad",
      "Focus: Alpha",
      "Focus: Beta",
      "Focus: Gamma",
      "Focus: Delta",
    ]);
    expect(names.filter((n) => n.startsWith("Duel: "))).toHaveLength(6);
    expect(names).toContain("Metro");
    expect(names).toContain("Browser");
  });

  it("gives each seat one 1280x720 POV source on the team POV page", () => {
    const povs = povSources(relay());
    expect(povs).toHaveLength(4);
    const seats = povs.map((s) => {
      expect(s.settings.width).toBe(1280);
      expect(s.settings.height).toBe(720);
      const u = new URL(s.settings.url);
      expect(u.pathname).toBe("/overlay/cast/race/r1/pov");
      expect(u.searchParams.get("delay")).toBe("5");
      return u.searchParams.get("seat");
    });
    expect(seats.sort()).toEqual(["1", "2", "3", "4"]);
  });

  it("seats a duel's second hole with its own team's POV", () => {
    const c = relay();
    const duel = scenesOf(c).find((s) => s.name === "Duel: Alpha vs Gamma")!;
    const pov = sourceUnder(c, duel, "pov2");
    expect(new URL(pov.settings.url).searchParams.get("seat")).toBe("3");
    const items: Obj[] = duel.settings.items;
    const plate = sourcesOf(c).find(
      (s) => s.uuid === items[items.length - 1].source_uuid,
    )!;
    expect(new URL(plate.settings.url).searchParams.get("p2")).toBe(
      "team-cccccccc",
    );
  });

  it("keeps a solo race on the runners' Twitch players", () => {
    const c = buildObsCollection(input({ includeEvening: false }));
    for (const s of povSources(c)) {
      expect(s.settings.url).toMatch(/^https:\/\/player\.twitch\.tv\//);
    }
    expect(scenesOf(c).map((s) => s.name)).not.toContain("Teams");
  });
});
