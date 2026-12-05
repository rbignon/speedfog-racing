import { describe, it, expect } from "vitest";
import {
  CANVAS,
  sceneLayout,
  formatGeo,
  pierceableHoles,
  sceneSeatCount,
  type Rect,
  type CastSceneId,
} from "$lib/cast/layout";

const SCENES: CastSceneId[] = [
  "quad",
  "focus",
  "metro",
  "duel",
  "browser",
  "teams",
  "talk",
  "intro",
  "pause",
  "end",
];

function overlaps(a: Rect, b: Rect): boolean {
  return (
    a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
  );
}

describe("sceneLayout", () => {
  it("keeps every rectangle inside the canvas", () => {
    for (const scene of SCENES) {
      const { holes, panels } = sceneLayout(scene);
      for (const r of [...holes, ...Object.values(panels)]) {
        expect(r.x).toBeGreaterThanOrEqual(0);
        expect(r.y).toBeGreaterThanOrEqual(0);
        expect(r.x + r.w).toBeLessThanOrEqual(CANVAS.w);
        expect(r.y + r.h).toBeLessThanOrEqual(CANVAS.h);
      }
    }
  });

  // A fractional coordinate would reach the mask, the guides and the OBS
  // table: a caster can only type whole pixels into a source's transform.
  it("puts every rectangle on whole pixels", () => {
    for (const scene of SCENES) {
      for (const cams of [0, 1, 2]) {
        const { holes, panels } = sceneLayout(scene, { cams });
        for (const r of [...holes, ...Object.values(panels)]) {
          for (const v of [r.x, r.y, r.w, r.h]) {
            expect(Number.isInteger(v)).toBe(true);
          }
        }
      }
    }
  });

  it("never overlaps two holes", () => {
    for (const scene of SCENES) {
      const { holes } = sceneLayout(scene);
      for (let i = 0; i < holes.length; i++) {
        for (let j = i + 1; j < holes.length; j++) {
          expect(overlaps(holes[i], holes[j])).toBe(false);
        }
      }
    }
  });

  it("never lets a panel sit over a hole", () => {
    for (const scene of SCENES) {
      const { holes, panels } = sceneLayout(scene);
      for (const panel of Object.values(panels)) {
        for (const hole of holes) {
          expect(overlaps(panel, hole)).toBe(false);
        }
      }
    }
  });

  it("seats four runners and two cams on the quad scene", () => {
    const { holes } = sceneLayout("quad");
    expect(holes.filter((h) => h.role === "pov")).toHaveLength(4);
    expect(holes.filter((h) => h.role === "cam")).toHaveLength(2);
  });

  it("drops the cam holes when the caster has no camera", () => {
    const { holes } = sceneLayout("quad", { cams: 0 });
    expect(holes.filter((h) => h.role === "cam")).toHaveLength(0);
    expect(holes.filter((h) => h.role === "pov")).toHaveLength(4);
  });

  it("keeps one cam hole, the left one, when only one caster is on camera", () => {
    const { holes } = sceneLayout("quad", { cams: 1 });
    const cams = holes.filter((h) => h.role === "cam");
    expect(cams).toHaveLength(1);
    expect(cams[0].id).toBe("cam1");
  });

  it("promotes the focused slot to the hero rectangle", () => {
    const { holes } = sceneLayout("focus", { focus: 3 });
    const hero = holes.find((h) => h.role === "hero");
    expect(hero?.id).toBe("pov3");
    expect(hero?.w).toBe(1296);
    const smalls = holes.filter((h) => h.role === "pov").map((h) => h.id);
    expect(smalls).toEqual(["pov1", "pov2", "pov4"]);
  });

  it("seats the hero's runner card panel to the left of the hero hole", () => {
    const { holes, panels } = sceneLayout("focus", { focus: 1 });
    const hero = holes.find((h) => h.role === "hero")!;
    expect(panels.focus.x + panels.focus.w).toBeLessThanOrEqual(hero.x);
  });

  it("seats two runners side by side on the duel scene, the strip tiling beneath them", () => {
    const { holes, panels } = sceneLayout("duel");
    const povs = holes.filter((h) => h.role === "pov");
    expect(povs.map((h) => h.id)).toEqual(["pov1", "pov2"]);
    expect(povs[0].y).toBe(povs[1].y);
    expect(povs[0].w).toBe(povs[1].w);
    // The strip reads card, versus block, card, left to right, all of it
    // below the two POVs and above the desk band.
    expect(panels.duel1.x + panels.duel1.w).toBeLessThanOrEqual(
      panels.versus.x,
    );
    expect(panels.versus.x + panels.versus.w).toBeLessThanOrEqual(
      panels.duel2.x,
    );
    for (const p of [panels.duel1, panels.versus, panels.duel2]) {
      expect(p.y).toBeGreaterThanOrEqual(povs[0].y + povs[0].h);
      expect(p.y + p.h).toBeLessThanOrEqual(panels.race.y);
    }
  });

  // The duel's clock keeps the column the other full-desk scenes give it,
  // and the standings take the rest of that column beneath it.
  it("stacks the duel's standings under the clock, in the desk's right column", () => {
    for (const cams of [0, 1, 2]) {
      const { panels } = sceneLayout("duel", { cams });
      const desk = sceneLayout("focus", { cams }).panels.clock;
      const { clock, standings } = panels;
      expect({ x: clock.x, y: clock.y, w: clock.w }).toEqual({
        x: desk.x,
        y: desk.y,
        w: desk.w,
      });
      expect(standings.x).toBe(desk.x);
      expect(standings.w).toBe(desk.w);
      expect(standings.y).toBeGreaterThan(clock.y + clock.h);
      expect(standings.y + standings.h).toBe(desk.y + desk.h);
    }
  });

  // The quad's four POVs were too small at a third of the canvas, so its
  // desk alone is thinner and its POVs take the height the desk gives up;
  // the other race scenes keep the full desk.
  it("thins the desk on the quad scene alone, its POVs taking the height it frees", () => {
    const quad = sceneLayout("quad");
    const cam = (scene: CastSceneId) =>
      sceneLayout(scene).holes.find((h) => h.id === "cam1")!;
    for (const scene of ["focus", "duel", "metro", "browser"] as const) {
      expect(cam("quad").h).toBeLessThan(cam(scene).h);
      expect(sceneLayout(scene).panels.race.h).toBe(cam(scene).h);
    }
    expect(quad.panels.race.h).toBe(cam("quad").h);
    expect(cam("quad").w * 3).toBe(cam("quad").h * 4);
    const povs = quad.holes.filter((h) => h.role === "pov");
    for (const p of povs) expect(p.w * 9).toBe(p.h * 16);
    // The same 24px breath above the desk as the other scenes keep.
    const bottom = Math.max(...povs.map((p) => p.y + p.h));
    expect(quad.panels.race.y - bottom).toBe(24);
    const focus = sceneLayout("focus");
    expect(
      focus.panels.race.y - (focus.panels.focus.y + focus.panels.focus.h),
    ).toBe(24);
  });

  it("tiles the quad's cards and POVs edge to edge across the canvas", () => {
    const { holes, panels } = sceneLayout("quad");
    const row = [
      panels.card1,
      holes.find((h) => h.id === "pov1")!,
      holes.find((h) => h.id === "pov2")!,
      panels.card2,
    ];
    expect(row[0].x).toBe(16);
    for (let i = 1; i < row.length; i++) {
      expect(row[i].x).toBe(row[i - 1].x + row[i - 1].w + 16);
    }
    expect(row[3].x + row[3].w).toBe(CANVAS.w - 16);
    expect(panels.card1.h).toBe(row[1].h);
  });

  it("gives the metro scene one map hole and no POV", () => {
    const { holes } = sceneLayout("metro");
    expect(holes.filter((h) => h.role === "map")).toHaveLength(1);
    expect(holes.filter((h) => h.role === "pov")).toHaveLength(0);
  });

  // The caster's browser takes everything metro draws above its desk (map,
  // log and standings), and the desk stays the one metro shows.
  it("gives the browser scene metro's desk and one hole over the whole area above it", () => {
    for (const cams of [0, 1, 2]) {
      const browser = sceneLayout("browser", { cams });
      const metro = sceneLayout("metro", { cams });
      for (const key of ["race", "lockup", "clock"]) {
        expect(browser.panels[key]).toEqual(metro.panels[key]);
      }
      expect(browser.holes.filter((h) => h.role === "cam")).toEqual(
        metro.holes.filter((h) => h.role === "cam"),
      );
      const windows = browser.holes.filter((h) => h.role === "browser");
      expect(windows).toHaveLength(1);
      const { x, y, w, h } = windows[0];
      const above = [
        metro.holes.find((r) => r.role === "map")!,
        metro.panels.log,
        metro.panels.standings,
      ];
      const left = Math.min(...above.map((r) => r.x));
      const top = Math.min(...above.map((r) => r.y));
      expect({ x, y, w, h }).toEqual({
        x: left,
        y: top,
        w: Math.max(...above.map((r) => r.x + r.w)) - left,
        h: Math.max(...above.map((r) => r.y + r.h)) - top,
      });
    }
  });
});

// The intro, pause and end slates stand in for talk at the top of the
// frame: cutting from one to the other must leave the evening row (race
// cards, standings) exactly where it was, and nothing shows through.
describe("slate scenes", () => {
  it("cut no hole, whatever the cams", () => {
    for (const scene of ["intro", "pause", "end"] as CastSceneId[]) {
      for (const cams of [0, 1, 2]) {
        expect(sceneLayout(scene, { cams }).holes).toEqual([]);
      }
    }
  });

  it("keep talk's topline and evening row in place", () => {
    const talk = sceneLayout("talk").panels;
    for (const scene of ["intro", "pause", "end"] as CastSceneId[]) {
      const { panels } = sceneLayout(scene);
      for (const key of [
        "topline",
        "race1",
        "race2",
        "race3",
        "separator",
        "standings",
      ]) {
        expect(panels[key]).toEqual(talk[key]);
      }
    }
  });

  it("give their own content the whole band talk gives its cams and lockup", () => {
    const talk = sceneLayout("talk", { cams: 2 });
    const top = [...talk.holes, talk.panels.lockup];
    const left = Math.min(...top.map((r) => r.x));
    const y = Math.min(...top.map((r) => r.y));
    const hero = sceneLayout("intro").panels.hero;
    expect(hero).toEqual({
      x: left,
      y,
      w: Math.max(...top.map((r) => r.x + r.w)) - left,
      h: Math.max(...top.map((r) => r.y + r.h)) - y,
    });
  });
});

// The race versions of talk and the slates list the race's own field where
// an event's carry its race cards and standings: the same band, so a cut
// between them keeps it in place.
describe("evening band panels", () => {
  it("spans the event band, from the first race card to the standings' edge", () => {
    const { panels } = sceneLayout("talk", { cams: 2 });
    expect(panels.field.x).toBe(panels.race1.x);
    expect(panels.field.x + panels.field.w).toBe(
      panels.standings.x + panels.standings.w,
    );
    expect([panels.field.y, panels.field.h]).toEqual([
      panels.race1.y,
      panels.race1.h,
    ]);
    expect(sceneLayout("end").panels.field).toEqual(panels.field);
  });

  it("splits the band into one block per team", () => {
    const { panels } = sceneLayout("intro", { teams: 3 });
    expect(
      [1, 2, 3].map((i) => [panels[`band${i}`].x, panels[`band${i}`].w]),
    ).toEqual([
      [16, 618],
      [650, 618],
      [1284, 618],
    ]);
    expect(panels.band4).toBeUndefined();
    expect(sceneLayout("talk", { cams: 2 }).panels.band1).toBeUndefined();
  });
});

describe("formatGeo", () => {
  it("prints the label, the origin and the size the way OBS asks for them", () => {
    const rect = {
      id: "pov1",
      role: "pov" as const,
      label: "POV 1",
      x: 248,
      y: 16,
      w: 704,
      h: 396,
    };
    expect(formatGeo(rect)).toBe("POV 1  248,16  704x396");
  });
});

describe("pierceableHoles", () => {
  it("never pierces the map hole, seatedSlots or not", () => {
    const { holes } = sceneLayout("metro");
    expect(pierceableHoles(holes).some((h) => h.role === "map")).toBe(false);
    expect(
      pierceableHoles(holes, [1, 2, 3, 4]).some((h) => h.role === "map"),
    ).toBe(false);
  });

  it("pierces the browser hole, which the caster's own capture fills", () => {
    const { holes } = sceneLayout("browser");
    expect(pierceableHoles(holes).some((h) => h.role === "browser")).toBe(true);
  });

  it("pierces every POV and cam hole when seatedSlots is omitted", () => {
    const { holes } = sceneLayout("quad");
    const pierced = pierceableHoles(holes);
    expect(pierced.filter((h) => h.role === "pov")).toHaveLength(4);
    expect(pierced.filter((h) => h.role === "cam")).toHaveLength(2);
  });

  it("leaves an unseated POV hole unpierced, but keeps the seated ones and the cams", () => {
    const { holes } = sceneLayout("quad");
    const pierced = pierceableHoles(holes, [1, 2, 4]);
    expect(pierced.map((h) => h.id).sort()).toEqual(
      ["cam1", "cam2", "pov1", "pov2", "pov4"].sort(),
    );
  });

  it("leaves the hero hole unpierced when its own slot has no seated runner", () => {
    const { holes } = sceneLayout("focus", { focus: 4 });
    const pierced = pierceableHoles(holes, [1, 2, 3]);
    expect(pierced.some((h) => h.id === "pov4")).toBe(false);
    expect(pierced.filter((h) => h.role === "pov")).toHaveLength(3);
  });
});

describe("teams scene", () => {
  const MAIN = { x: 16, y: 16, w: 1888, h: 736 };
  const columns = (teams: number) =>
    Object.entries(sceneLayout("teams", { teams }).panels)
      .filter(([name]) => name.startsWith("team"))
      .map(([, rect]) => rect);

  it("splits the main area into one equal column per team", () => {
    for (const n of [1, 2, 3, 4]) {
      const cols = columns(n);
      expect(cols).toHaveLength(n);
      for (const c of cols) {
        expect(c.x).toBeGreaterThanOrEqual(MAIN.x);
        expect(c.y).toBe(MAIN.y);
        expect(c.x + c.w).toBeLessThanOrEqual(MAIN.x + MAIN.w);
        expect(c.h).toBe(MAIN.h);
        expect(c.w).toBe(cols[0].w);
      }
      for (let i = 0; i < cols.length; i++) {
        for (let j = i + 1; j < cols.length; j++) {
          expect(overlaps(cols[i], cols[j])).toBe(false);
        }
      }
    }
  });

  it("draws at most four columns", () => {
    expect(columns(6)).toHaveLength(4);
  });

  it("keeps the full desk with its cam holes", () => {
    const layout = sceneLayout("teams", { cams: 2, teams: 3 });
    expect(layout.holes.map((h) => h.id)).toEqual(["cam1", "cam2"]);
    expect(layout.panels.clock).toEqual(sceneLayout("metro").panels.clock);
  });
});

describe("sceneSeatCount", () => {
  it("seats four on quad, focus and teams, two on duel, none elsewhere", () => {
    expect(sceneSeatCount("quad")).toBe(4);
    expect(sceneSeatCount("focus")).toBe(4);
    expect(sceneSeatCount("teams")).toBe(4);
    expect(sceneSeatCount("duel")).toBe(2);
    expect(sceneSeatCount("metro")).toBe(0);
    expect(sceneSeatCount("browser")).toBe(0);
  });
});
