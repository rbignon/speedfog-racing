import { afterEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/svelte";
import { raceStore } from "$lib/stores/race.svelte";
import { parseCastParams } from "$lib/cast/params";
import type { WsParticipant } from "$lib/websocket";
import { fetchRace } from "$lib/api";

// The scene reads the race again when its field changes; a read nobody
// answers keeps the other tests on the race they were handed.
vi.mock("$lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/api")>()),
  fetchRace: vi.fn(() => new Promise(() => {})),
}));

vi.mock("$app/state", () => ({
  page: {
    url: new URL("http://localhost/overlay/cast/race/r-1/duel?cams=2"),
  },
}));

// The cards' weapon line loads its catalogue over the network on mount.
vi.mock("$lib/stores/weaponsCatalogue.svelte", () => ({
  loadCatalogue: () => Promise.resolve(),
  isCatalogueReady: () => true,
  getWeaponName: (id: number) => `Weapon ${id}`,
}));

import DuelScene from "../../routes/overlay/cast/race/[id]/duel/+page.svelte";

function runner(i: number): WsParticipant {
  return {
    id: `p-${i}`,
    twitch_username: `runner${i}`,
    twitch_display_name: `Runner${i}`,
    status: "playing",
    current_zone: null,
    current_layer: 3,
    igt_ms: 90_000,
    death_count: 0,
    color_index: i,
    mod_connected: true,
    zone_history: null,
    equipped_badge_id: null,
    equipped_name_template_id: null,
  } as unknown as WsParticipant;
}

function renderScene(field: number) {
  raceStore.participants = Array.from({ length: field }, (_, i) => runner(i));
  return render(DuelScene, {
    props: {
      data: {
        race: {
          id: "r-1",
          name: "Group C - Race 3 - Standard",
          status: "running",
          started_at: new Date(Date.now() - 60_000).toISOString(),
          participants: [],
          seed_total_layers: 10,
        },
        castParams: parseCastParams(new URL("http://localhost/?cams=2")),
        partnerName: null,
      },
    } as never,
  });
}

afterEach(() => {
  raceStore.participants = [];
});

// The cards and the versus block follow the two seated runners only; the
// standings are what keeps the rest of the field, and each runner's gap to
// the leader, on screen.
describe("cast duel scene: standings", () => {
  it("lists a four-runner group whole, the two runners off screen included", () => {
    const { container } = renderScene(4);
    const names = [...container.querySelectorAll(".clb .lrow .nm")].map(
      (n) => n.textContent,
    );
    expect(names).toEqual(["Runner0", "Runner1", "Runner2", "Runner3"]);
    expect(container.querySelector(".clb .lrow.more")).toBeNull();
  });
});

// A stage-following scene moves to the stage's next race in place: SvelteKit
// keeps the page and hands it the new race as `data`, so the cards must read
// that race's avatars, not the first race's.
describe("cast duel scene: a stage hand-over", () => {
  function raceData(id: string, prefix: string) {
    return {
      race: {
        id,
        name: `Race ${id}`,
        status: "running",
        started_at: new Date(Date.now() - 60_000).toISOString(),
        participants: [0, 1].map((i) => ({
          id: `${prefix}-${i}`,
          user: { twitch_avatar_url: `${id}-${i}.png` },
        })),
        relay_team_size: null,
        seed_total_layers: 10,
      },
      castParams: parseCastParams(new URL("http://localhost/?cams=2")),
      partnerName: null,
    };
  }

  it("shows the next race's avatars", async () => {
    raceStore.participants = [0, 1].map((i) => ({
      ...runner(i),
      id: `a-${i}`,
    }));
    const { container, rerender } = render(DuelScene, {
      props: { data: raceData("r-1", "a") } as never,
    });
    raceStore.participants = [0, 1].map((i) => ({
      ...runner(i),
      id: `b-${i}`,
    }));
    await rerender({ data: raceData("r-2", "b") } as never);
    const avatars = [...container.querySelectorAll("img.dav")].map((img) =>
      img.getAttribute("src"),
    );
    expect(avatars).toEqual(["r-2-0.png", "r-2-1.png"]);
  });
});

// A runner who joins after the OBS source loaded is not in the race the
// scene was handed: it reads the race again to picture them.
describe("cast duel scene: a runner who joins later", () => {
  it("shows their avatar", async () => {
    const race = (ids: number[]) => ({
      id: "r-1",
      name: "Race r-1",
      status: "running",
      started_at: new Date(Date.now() - 60_000).toISOString(),
      participants: ids.map((i) => ({
        id: `p-${i}`,
        user: { twitch_avatar_url: i === 1 ? "late.png" : "early.png" },
      })),
      relay_team_size: null,
      seed_total_layers: 10,
    });
    vi.mocked(fetchRace).mockResolvedValueOnce(race([0, 1]) as never);
    raceStore.participants = [runner(0), runner(1)];
    const { container } = render(DuelScene, {
      props: {
        data: {
          race: race([0]),
          castParams: parseCastParams(new URL("http://localhost/?cams=2")),
          partnerName: null,
        },
      } as never,
    });
    await vi.waitFor(() =>
      expect(container.querySelector('img.dav[src="late.png"]')).not.toBeNull(),
    );
    expect(fetchRace).toHaveBeenCalledWith("r-1");
  });
});

// In setup the server keeps a team its organizer created ahead as a row with
// no members; the setup panel and the OBS file seat only teams with members,
// and the scenes seat the same ones.
describe("cast duel scene: a relay race in setup", () => {
  it("seats no team without members", () => {
    const team = (i: number, members: string[]) =>
      ({
        ...runner(i),
        id: `t-${i}`,
        twitch_username: `team-t${i}`,
        twitch_display_name: ["Empty", "Alpha", "Beta"][i],
        status: "registered",
        relay_cap: 10,
        relay_holder_id: null,
        relay_members: members.map((m) => ({
          participant_id: m,
          name: m,
          zones: 0,
          status: "registered",
          online: true,
          ready: false,
          validated: false,
        })),
      }) as unknown as WsParticipant;
    raceStore.participants = [team(0, []), team(1, ["a"]), team(2, ["b"])];
    const { container } = render(DuelScene, {
      props: {
        data: {
          race: {
            id: "r-1",
            name: "Relay",
            status: "setup",
            started_at: null,
            participants: [],
            relay_team_size: 2,
            relay_teams: [],
            seed_total_layers: 10,
          },
          castParams: parseCastParams(new URL("http://localhost/?cams=2")),
          partnerName: null,
        },
      } as never,
    });
    const names = [...container.querySelectorAll(".dname")].map((n) =>
      n.textContent?.trim(),
    );
    expect(names).toEqual(["Alpha", "Beta"]);
  });
});
