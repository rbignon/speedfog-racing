import { afterEach, describe, expect, it, vi } from "vitest";
import { flushSync } from "svelte";
import { render } from "@testing-library/svelte";
import { raceStore } from "$lib/stores/race.svelte";
import { parseCastParams } from "$lib/cast/params";
import type { WsParticipant } from "$lib/websocket";

vi.mock("$app/state", () => ({
  page: {
    url: new URL("http://localhost/overlay/cast/race/r-1/talk?cams=2"),
  },
}));

// The scenes read the race again when its field changes; a read nobody
// answers keeps them on the race they were handed.
vi.mock("$lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/api")>()),
  fetchRace: vi.fn(() => new Promise(() => {})),
}));

import RaceTalk from "../../routes/overlay/cast/race/[id]/talk/+page.svelte";
import RaceSlate from "../../routes/overlay/cast/race/[id]/[scene=castSlate]/+page.svelte";

const START = "2026-12-05T21:00:00Z";

function runner(name: string, over: Partial<WsParticipant> = {}) {
  return {
    id: name,
    twitch_username: name,
    twitch_display_name: name,
    status: "playing",
    current_zone: null,
    current_layer: 3,
    igt_ms: 2_749_000,
    death_count: 0,
    color_index: 0,
    mod_connected: true,
    zone_history: null,
    equipped_badge_id: null,
    equipped_name_template_id: null,
    ...over,
  } as unknown as WsParticipant;
}

function team(i: number, members: string[], over: Partial<WsParticipant> = {}) {
  return runner(`team-t${i}`, {
    id: `t-${i}`,
    twitch_display_name: ["Alpha", "Beta", "Empty"][i],
    color_index: i,
    relay_cap: 10,
    relay_holder_id: members[0] ?? null,
    relay_members: members.map((m) => ({
      participant_id: m,
      name: m,
      zones: 0,
      status: "playing",
      online: true,
      ready: false,
      validated: false,
    })),
    ...over,
  });
}

function raceData(over: Record<string, unknown> = {}) {
  return {
    race: {
      id: "r-1",
      name: "Friday Night Fog",
      status: "setup",
      started_at: null,
      scheduled_at: START,
      pool_name: "standard",
      pool_display_name: "Standard",
      participants: [
        { id: "ana", user: { twitch_avatar_url: "ana.png" } },
        { id: "bob", user: { twitch_avatar_url: null } },
      ],
      relay_team_size: null,
      relay_teams: [],
      seed_total_layers: 30,
      ...over,
    },
    castParams: parseCastParams(new URL("http://localhost/?cams=2")),
    partnerName: null,
  };
}

function renderSlate(
  scene: "intro" | "pause" | "end",
  over: Record<string, unknown> = {},
) {
  return render(RaceSlate, {
    props: { data: { ...raceData(over), scene } } as never,
  });
}

const texts = (container: HTMLElement, selector: string) =>
  [...container.querySelectorAll(selector)].map((el) => el.textContent?.trim());

afterEach(() => {
  raceStore.participants = [];
  raceStore.race = null;
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("a race's own intro", () => {
  it("counts down to the race's scheduled start, and drops the clock once it runs", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(START) - 754_500);
    raceStore.participants = [runner("ana", { status: "ready" })];
    const { container } = renderSlate("intro");
    expect(texts(container, ".clock-text")).toEqual(["12:35"]);
    expect(texts(container, ".ev")).toEqual(["Friday Night Fog"]);

    raceStore.race = {
      status: "running",
      started_at: new Date(Date.now() - 60_000).toISOString(),
    } as unknown as typeof raceStore.race;
    flushSync();
    expect(container.querySelector(".clock")).toBeNull();
  });

  // The intro is loaded long before the start: an organizer who renames the
  // race or moves its start meanwhile reaches it through race_info_update.
  it("follows a rename and a new start time made after it loaded", () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(START) - 754_500);
    const { container } = renderSlate("intro");
    raceStore.race = {
      id: "r-1",
      name: "Saturday Fog",
      status: "setup",
      started_at: null,
      scheduled_at: new Date(Date.parse(START) + 600_000).toISOString(),
    } as unknown as typeof raceStore.race;
    flushSync();
    expect(texts(container, ".ev")).toEqual(["Saturday Fog"]);
    expect(texts(container, ".tl-left")).toEqual(["Saturday Fog"]);
    expect(texts(container, ".clock-text")).toEqual(["22:35"]);

    raceStore.race = {
      ...raceStore.race,
      scheduled_at: null,
    } as unknown as typeof raceStore.race;
    flushSync();
    expect(container.querySelector(".clock")).toBeNull();
    expect(texts(container, ".tl-right")).toEqual([""]);
  });

  it("shows no clock and no date without a scheduled start", () => {
    const { container } = renderSlate("intro", { scheduled_at: null });
    expect(container.querySelector(".clock")).toBeNull();
    expect(texts(container, ".tl-right")).toEqual([""]);
    expect(texts(container, ".tl-left")).toEqual(["Friday Night Fog"]);
  });

  it("names a relay race beside its pool", () => {
    const { container } = renderSlate("intro", { relay_team_size: 2 });
    expect(texts(container, ".stage")).toEqual(["StandardRelay"]);
  });
});

describe("a race's own talk", () => {
  it("lists a solo race's field in the band", () => {
    raceStore.participants = ["ana", "bob", "cid", "dan"].map((n) => runner(n));
    const { container } = render(RaceTalk, {
      props: { data: raceData({ status: "running" }) } as never,
    });
    expect(container.querySelectorAll(".rank .rrow")).toHaveLength(4);
    expect(container.querySelector(".block")).toBeNull();
  });

  // sceneStatus wakes on its own timer, never on the time it writes: a
  // wall clock that moves between two reads (a loaded machine) must not
  // send it round again.
  it("renders a running race on a clock that moves at every read", () => {
    let t = Date.parse(START) + 60_000;
    vi.spyOn(Date, "now").mockImplementation(() => (t += 1));
    raceStore.participants = ["ana", "bob"].map((n) => runner(n));
    const { container } = render(RaceTalk, {
      props: {
        data: raceData({ status: "running", started_at: START }),
      } as never,
    });
    expect(container.querySelectorAll(".rank .rrow")).toHaveLength(2);
  });

  // In setup the server keeps a team its organizer created ahead as a row
  // with no members: the band leaves it out, like every other scene.
  it("draws one block per team with members on a relay race", () => {
    raceStore.participants = [team(0, ["ana"]), team(1, ["bob"]), team(2, [])];
    const { container } = render(RaceTalk, {
      props: { data: raceData({ relay_team_size: 1 }) } as never,
    });
    expect(texts(container, ".block .tname")).toEqual(["Alpha", "Beta"]);
    expect(container.querySelector(".rank")).toBeNull();
  });
});

describe("a race's own end slate", () => {
  it("puts the winner up front once the race is over", () => {
    raceStore.race = {
      status: "finished",
      started_at: "2026-12-05T21:00:00Z",
    } as unknown as typeof raceStore.race;
    raceStore.participants = [
      runner("ana", { status: "finished" }),
      runner("bob", { status: "abandoned" }),
    ];
    const { container } = renderSlate("end", {
      status: "finished",
      started_at: "2026-12-05T21:00:00Z",
    });
    expect(texts(container, ".headliner .hn")).toEqual(["ana"]);
    expect(texts(container, ".headliner .hp")).toEqual(["45:49"]);
    expect(container.querySelector(".headliner img")?.getAttribute("src")).toBe(
      "ana.png",
    );
    expect(texts(container, ".eyebrow")).toEqual([""]);
  });
});
