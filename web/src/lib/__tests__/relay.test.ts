import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { RaceDetail, RelayTeam } from "$lib/api";
import type { RelayMember, WsParticipant } from "$lib/websocket";
import type { ZoneHistoryEntry } from "$lib/zone-history";
import {
  byLiveRow,
  coalesced,
  isValidRelayTeamSize,
  needsRaceRefetch,
  ownLiveRow,
  ownRunStatus,
  relayCap,
  relayCapSentence,
  relayCapacity,
  relaySizeFloor,
  relayChoiceFor,
  relayHolderLine,
  relayPathHistory,
  relayMemberLabel,
  relayMemberState,
  relayRunnerNames,
  relayRuleLine,
  relaySharedZones,
  relayZoneRunners,
  relayRunnerRows,
  relayRosterLines,
  relaySeatCard,
  relayLastRunnerId,
  relaySeatKey,
  relaySeatPool,
  relaySeatRunnerId,
  relayStartBlocker,
  teamChoiceOptions,
  teamSlotAction,
  teamView,
} from "$lib/relay";

function team(over: Partial<RelayTeam> = {}): RelayTeam {
  return {
    id: "t1",
    name: "Team 1",
    color_index: 0,
    placeholder: false,
    first_runner_id: null,
    member_ids: [],
    status: "registered",
    ...over,
  };
}

describe("relayCap", () => {
  it("computes ceil(layers / members) + 1 like the server", () => {
    expect([
      relayCap(30, 3),
      relayCap(12, 3),
      relayCap(13, 3),
      relayCap(30, 2),
      relayCap(30, 6),
    ]).toEqual([11, 5, 6, 16, 6]);
  });

  it("counts a team with no active member as one", () => {
    expect(relayCap(12, 0)).toBe(13);
  });
});

describe("relayCapSentence", () => {
  it("writes the cap for the pool's zone count and the team size", () => {
    expect(relayCapSentence(30, 3)).toBe(
      "30 zones, teams of 3: 11 zones max per runner.",
    );
  });

  it("says nothing without a zone count", () => {
    expect([
      relayCapSentence(null, 3),
      relayCapSentence(undefined, 3),
      relayCapSentence(0, 3),
    ]).toEqual([null, null, null]);
  });
});

describe("isValidRelayTeamSize", () => {
  it("accepts integers from 2 to 6 only", () => {
    const accepted = [null, 1, 2, 6, 7, 2.5, 0].map(isValidRelayTeamSize);
    expect(accepted).toEqual([false, false, true, true, false, false, false]);
  });

  it("gives no cap sentence for an invalid size", () => {
    expect(relayCapSentence(30, 1)).toBeNull();
    expect(relayCapSentence(30, null)).toBeNull();
  });
});

describe("teamSlotAction", () => {
  const visitor = { participantTeamId: null, canRegister: true };

  it("offers Join to a visitor and Move to a runner of another team", () => {
    expect(teamSlotAction(team({ member_ids: ["a"] }), 3, visitor)).toBe(
      "join",
    );
    expect(
      teamSlotAction(team({ id: "t2", member_ids: ["a"] }), 3, {
        participantTeamId: "t1",
        canRegister: true,
      }),
    ).toBe("move");
  });

  it("offers nothing on the viewer's own team, a full team, or to someone who cannot register", () => {
    expect(
      teamSlotAction(team({ id: "t1", member_ids: ["a"] }), 3, {
        participantTeamId: "t1",
        canRegister: true,
      }),
    ).toBeNull();
    expect(
      teamSlotAction(team({ member_ids: ["a", "b", "c"] }), 3, visitor),
    ).toBeNull();
    expect(
      teamSlotAction(team(), 3, {
        participantTeamId: null,
        canRegister: false,
      }),
    ).toBeNull();
  });
});

describe("relayCapacity", () => {
  const four = [team(), team(), team(), team()];

  it("counts in teams once runners cannot create them", () => {
    expect(relayCapacity(four, 3, false, 30)).toBe(12);
  });

  it("falls back to the open-registration maximum, else null", () => {
    expect(relayCapacity(four, 3, true, 30)).toBe(30);
    expect(relayCapacity(four, 3, true, null)).toBeNull();
  });

  it("never counts more seats than the open-registration maximum", () => {
    const eleven = Array.from({ length: 11 }, () => team());
    expect(relayCapacity(eleven, 3, false, 30)).toBe(30);
    expect(relayCapacity(eleven, 3, false, null)).toBe(33);
  });
});

describe("relayRunnerRows", () => {
  it("lists the runners of the team rows with their own status", () => {
    const rows = [
      {
        id: "t1",
        twitch_username: "team-t1",
        twitch_display_name: "Red Team",
        status: "playing",
        relay_members: [
          { participant_id: "m1", name: "Kiofto", status: "playing" },
          { participant_id: "m2", name: "wospince", status: "disqualified" },
        ],
      },
      {
        id: "t2",
        twitch_username: "team-t2",
        twitch_display_name: "Blue Team",
        status: "playing",
        relay_members: [],
      },
    ] as never;

    expect(relayRunnerRows(rows)).toEqual([
      {
        id: "m1",
        twitch_username: "Kiofto",
        twitch_display_name: "Kiofto",
        status: "playing",
      },
      {
        id: "m2",
        twitch_username: "wospince",
        twitch_display_name: "wospince",
        status: "disqualified",
      },
    ]);
  });
});

describe("relayStartBlocker", () => {
  const red = team({
    id: "a",
    name: "Red",
    member_ids: ["a1", "a2"],
    first_runner_id: "a1",
  });
  const blue = team({
    id: "b",
    name: "Blue",
    member_ids: ["b1", "b2"],
    first_runner_id: "b2",
  });
  // Blue's first runner is not ready; its other member is.
  const ready = { a1: "ready", a2: "ready", b1: "ready", b2: "registered" };

  it("needs two teams with members, empty placeholders left out", () => {
    const placeholder = team({ id: "c", placeholder: true });
    expect(relayStartBlocker([red, placeholder], ready)).toBe(
      "At least 2 teams are required to start a relay race",
    );
    expect(relayStartBlocker([], ready)).toBe(
      "At least 2 teams are required to start a relay race",
    );
  });

  it("names the first team whose first runner is not ready", () => {
    expect(relayStartBlocker([red, blue], ready)).toBe(
      "Blue's first runner is not ready",
    );
  });

  it("names a team with members and no first runner", () => {
    const lost = team({ id: "d", name: "Green", member_ids: ["d1"] });
    expect(relayStartBlocker([red, lost], { ...ready, d1: "ready" })).toBe(
      "Green has no first runner",
    );
    // A first runner who is no longer a member (a stale page) is none either.
    const gone = team({ ...lost, first_runner_id: "moved" });
    expect(relayStartBlocker([red, gone], { ...ready, moved: "ready" })).toBe(
      "Green has no first runner",
    );
  });

  it("lets the race start once every first runner is ready, alone or not", () => {
    const placeholder = team({ id: "c", placeholder: true });
    expect(
      relayStartBlocker([red, blue, placeholder], {
        ...ready,
        b1: "registered",
        b2: "ready",
      }),
    ).toBeNull();
  });
});

describe("teamView", () => {
  it("groups the participants by team, in team order, members in team order", () => {
    const view = teamView(
      [
        team({ id: "t1", member_ids: ["b", "a"] }),
        team({ id: "t2", member_ids: [] }),
      ],
      [{ id: "a" }, { id: "b" }, { id: "stray" }],
    );
    expect(view.map((v) => [v.team.id, v.members.map((m) => m.id)])).toEqual([
      ["t1", ["b", "a"]],
      ["t2", []],
    ]);
  });
});

describe("teamChoiceOptions", () => {
  const teams = [
    team({ id: "a", name: "Red", member_ids: ["x"] }),
    team({ id: "b", name: "Blue", member_ids: ["x", "y"] }),
    team({ id: "c", name: "Empty", placeholder: true }),
  ];

  it("lists the teams with a free slot, then New team when allowed", () => {
    expect(teamChoiceOptions(teams, 2, true)).toEqual([
      { value: "a", label: "Red (1/2)" },
      { value: "c", label: "Empty (0/2)" },
      { value: "new", label: "New team" },
    ]);
    expect(teamChoiceOptions(teams, 2, false).map((o) => o.value)).toEqual([
      "a",
      "c",
    ]);
  });

  it("turns a value into the request body", () => {
    expect(relayChoiceFor("a")).toEqual({ relay_team_id: "a" });
    expect(relayChoiceFor("new")).toEqual({ create_team: true });
  });
});

describe("ownLiveRow", () => {
  const row = (id: string, username: string, ids: string[] | null) => ({
    id,
    twitch_username: username,
    status: "playing",
    relay_members: ids?.map((participant_id) => ({
      participant_id,
      status: "playing",
    })),
  });
  const rows = [
    row("team-a", "team-a1", ["p1", "p2"]),
    row("team-b", "team-b1", ["p3"]),
    row("team-c", "team-c1", []),
  ];

  it("finds the team listing the participant", () => {
    expect(ownLiveRow(rows, "p3", "bob", true)?.id).toBe("team-b");
  });

  it("is null for a viewer no team lists, and a team with no members matches nobody", () => {
    expect(ownLiveRow(rows, "p9", "bob", true)).toBeNull();
  });

  it("goes by the username on a solo race, without a pass over the rows for a team", () => {
    // Every live message recomputes it on the race page: a solo race, a
    // daily's 90 rows included, must not pay a search that cannot match.
    let reads = 0;
    const solo = ["alice", "bob"].map((username, i) => ({
      id: `s${i + 1}`,
      twitch_username: username,
      status: "playing",
      get relay_members() {
        reads += 1;
        return null;
      },
    }));
    expect(ownLiveRow(solo, "p2", "bob", false)?.id).toBe("s2");
    expect(reads).toBe(0);
  });
});

describe("coalesced", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  /** A run the test ends by hand, like a request in flight. */
  function slowRun() {
    const ends: (() => void)[] = [];
    const run = vi.fn(() => new Promise<void>((end) => ends.push(end)));
    const end = async () => {
      ends.shift()?.();
      await vi.advanceTimersByTimeAsync(0);
    };
    return { run, end };
  }

  it("answers a burst of requests with one run, a delay after the first", async () => {
    const { run } = slowRun();
    const job = coalesced(run, 250);
    job.request();
    await vi.advanceTimersByTimeAsync(200);
    job.request();
    job.request();
    expect(run).not.toHaveBeenCalled();
    // The delay is not pushed back: a steady stream cannot starve the run.
    await vi.advanceTimersByTimeAsync(50);
    expect(run).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("never has two runs in flight: requests during one get a single run after it", async () => {
    const { run, end } = slowRun();
    const job = coalesced(run, 250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    job.request();
    await vi.advanceTimersByTimeAsync(2000);
    expect(run).toHaveBeenCalledTimes(1); // still in flight

    await end();
    await vi.advanceTimersByTimeAsync(250);
    expect(run).toHaveBeenCalledTimes(2); // what changed during the first
    await end();
    await vi.advanceTimersByTimeAsync(2000);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("goes on after a run that failed", async () => {
    const run = vi
      .fn<() => Promise<void>>()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue();
    const job = coalesced(run, 250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("goes on after a run that threw before it returned a promise", async () => {
    const run = vi
      .fn<() => Promise<void>>()
      .mockImplementationOnce(() => {
        throw new Error("no promise");
      })
      .mockResolvedValue();
    const job = coalesced(run, 250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("runs nothing once cancelled, a run owed after the one in flight included", async () => {
    const { run, end } = slowRun();
    const job = coalesced(run, 250);
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    job.request();
    await vi.advanceTimersByTimeAsync(250); // owed after the run in flight
    job.request();
    job.cancel();
    await end();
    await vi.advanceTimersByTimeAsync(2000);
    expect(run).toHaveBeenCalledTimes(1);
    // Not for good: the next request counts again.
    job.request();
    await vi.advanceTimersByTimeAsync(250);
    expect(run).toHaveBeenCalledTimes(2);
  });
});

describe("ownRunStatus", () => {
  const team = (own: string) => ({
    id: "t",
    twitch_username: "team-t",
    status: "playing",
    relay_members: [{ participant_id: "p1", status: own }],
  });

  it("is the member's own status once they are out, else the row's", () => {
    expect(ownRunStatus(team("abandoned"), "p1")).toBe("abandoned");
    expect(ownRunStatus(team("disqualified"), "p1")).toBe("disqualified");
    expect(ownRunStatus(team("ready"), "p1")).toBe("playing");
    expect(ownRunStatus(team("abandoned"), "other")).toBe("playing");
    expect(ownRunStatus(null, "p1")).toBeUndefined();
  });
});

describe("needsRaceRefetch", () => {
  const solo = [{ id: "a" }, { id: "b" }];
  const teams = [
    {
      id: "t1",
      relay_members: [{ participant_id: "a" }, { participant_id: "b" }],
    },
    { id: "t2", relay_members: [{ participant_id: "c" }] },
  ];

  it("compares runner ids on a solo race", () => {
    const base = { isRelay: false, raceStatus: "running", loaded: true };
    expect(needsRaceRefetch({ ...base, rows: solo, restIds: ["b", "a"] })).toBe(
      false,
    );
    expect(needsRaceRefetch({ ...base, rows: solo, restIds: ["a"] })).toBe(
      true,
    );
    expect(needsRaceRefetch({ ...base, rows: [], restIds: ["a"] })).toBe(false);
  });

  it("re-fetches on every replacement of a relay race in setup, once loaded", () => {
    const base = {
      isRelay: true,
      raceStatus: "setup",
      rows: teams,
      restIds: ["a", "b", "c"],
    };
    expect(needsRaceRefetch({ ...base, loaded: true })).toBe(true);
    expect(needsRaceRefetch({ ...base, loaded: false })).toBe(false);
  });

  it("re-fetches a running relay race only when its members changed", () => {
    const base = {
      isRelay: true,
      raceStatus: "running",
      loaded: true,
      rows: teams,
    };
    expect(needsRaceRefetch({ ...base, restIds: ["c", "a", "b"] })).toBe(false);
    expect(needsRaceRefetch({ ...base, restIds: ["a", "b", "c", "d"] })).toBe(
      true,
    );
    expect(needsRaceRefetch({ ...base, restIds: ["a", "b"] })).toBe(true);
  });
});

function member(over: Partial<RelayMember> = {}): RelayMember {
  return {
    participant_id: "a",
    name: "Kiofto",
    zones: 3,
    status: "playing",
    online: true,
    ready: false,
    validated: false,
    ...over,
  };
}

function teamRow(over: Partial<WsParticipant> = {}): WsParticipant {
  return {
    id: "t1",
    twitch_username: "red_team",
    twitch_display_name: "Red Team",
    status: "playing",
    current_zone: null,
    current_layer: 4,
    igt_ms: 1000,
    death_count: 0,
    color_index: 0,
    mod_connected: true,
    zone_history: null,
    relay_holder: "Kiofto",
    relay_holder_id: "a",
    relay_cap: 5,
    relay_members: [member()],
    ...over,
  };
}

describe("relayHolderLine", () => {
  it("writes the zone alone on an unfolded team: its members name the holder", () => {
    expect(relayHolderLine(teamRow(), "Leyndell", false)).toBe("Leyndell");
    expect(relayHolderLine(teamRow(), null, false)).toBeNull();
  });

  it("names the holder again on a folded team", () => {
    expect(relayHolderLine(teamRow(), "Leyndell", true)).toBe(
      "Kiofto, Leyndell",
    );
    expect(relayHolderLine(teamRow(), null, true)).toBe("Kiofto");
  });

  it("never writes offline: the dots carry it", () => {
    const row = teamRow({ relay_holder: "Linlin_Tv", mod_connected: false });
    expect(relayHolderLine(row, "Raya Lucaria", false)).toBe("Raya Lucaria");
    expect(relayHolderLine(row, "Raya Lucaria", true)).toBe(
      "Linlin_Tv, Raya Lucaria",
    );
  });

  it("says the baton is free, folded or not", () => {
    const row = teamRow({ relay_holder: null, relay_holder_id: null });
    expect(relayHolderLine(row, "Leyndell", false)).toBe("Baton free");
    expect(relayHolderLine(row, "Leyndell", true)).toBe("Baton free");
  });

  it("has no line for a team that is not playing or a row that is not a team", () => {
    expect(
      relayHolderLine(teamRow({ status: "finished" }), "x", true),
    ).toBeNull();
    expect(
      relayHolderLine(teamRow({ relay_members: undefined }), "x", true),
    ).toBeNull();
  });
});

describe("relayMemberState", () => {
  it("tells the holder from the waiting and the out", () => {
    expect(relayMemberState(member(), "a")).toBe("playing");
    expect(relayMemberState(member({ participant_id: "b" }), "a")).toBe(
      "waiting",
    );
    expect(
      relayMemberState(
        member({ participant_id: "c", status: "abandoned" }),
        "a",
      ),
    ).toBe("out");
  });

  it("keeps a disqualified holder out, whatever the team does", () => {
    expect(relayMemberState(member({ status: "disqualified" }), "a")).toBe(
      "out",
    );
  });

  it("treats everyone as waiting when the baton is free", () => {
    expect(relayMemberState(member(), null)).toBe("waiting");
    expect(relayMemberState(member(), undefined)).toBe("waiting");
  });

  it("reads finished before the holder", () => {
    expect(relayMemberState(member({ status: "finished" }), "a")).toBe(
      "finished",
    );
  });
});

describe("relayMemberLabel", () => {
  it("names the state without the connection, which the dot carries", () => {
    expect(relayMemberLabel(member({ online: false }), "a")).toBe(
      "Holding the baton",
    );
    expect(
      relayMemberLabel(member({ participant_id: "b", online: false }), "a"),
    ).toBe("Waiting for the baton");
  });

  it("tells an abandon from a disqualification", () => {
    expect(relayMemberLabel(member({ status: "abandoned" }), "a")).toBe(
      "Out: abandoned",
    );
    expect(relayMemberLabel(member({ status: "disqualified" }), "a")).toBe(
      "Out: disqualified",
    );
  });

  it("reads a teammate of a disqualified team as out with the team, not as an abandon", () => {
    // The server puts the members still in as abandoned when it disqualifies
    // their team: they did not abandon.
    expect(relayMemberLabel(member({ status: "abandoned" }), "a", true)).toBe(
      "Out: team disqualified",
    );
    expect(
      relayMemberLabel(member({ status: "disqualified" }), "a", true),
    ).toBe("Out: disqualified");
  });

  it("reads the first runner as the holder before the start, the others as ready", () => {
    expect(relayMemberLabel(member({ status: "ready" }), "a")).toBe(
      "Holding the baton",
    );
    expect(
      relayMemberLabel(member({ participant_id: "b", status: "ready" }), "a"),
    ).toBe("Ready");
  });
});

describe("relayRuleLine", () => {
  it("writes the rule from the zone count, team size and cap", () => {
    expect(relayRuleLine(30, 3, 11)).toBe(
      "Relay: 30 zones, teams of 3, 11 zones max per runner on a full team (higher on a smaller one).",
    );
  });

  it("drops what the race does not give", () => {
    expect(relayRuleLine(null, 3, 11)).toBe(
      "Relay: teams of 3, 11 zones max per runner on a full team (higher on a smaller one).",
    );
    expect(relayRuleLine(30, 3, null)).toBe("Relay: 30 zones, teams of 3.");
  });
});

describe("byLiveRow", () => {
  it("leaves a solo race keyed by runner", () => {
    const runners = [
      { id: "a", relay_team_id: null },
      { id: "b", relay_team_id: null },
    ];
    expect(byLiveRow({ a: "one_shot" }, runners)).toEqual({ a: "one_shot" });
  });

  it("puts what is known of a relay runner on the row of their team", () => {
    const runners = [
      { id: "a", relay_team_id: "t1" },
      { id: "b", relay_team_id: "t1" },
      { id: "c", relay_team_id: "t2" },
    ];
    expect(byLiveRow({ b: "cheat", c: "other" }, runners)).toEqual({
      t1: "cheat",
      t2: "other",
    });
  });

  it("keeps the first entry when two teammates share a row", () => {
    const runners = [
      { id: "a", relay_team_id: "t1" },
      { id: "b", relay_team_id: "t1" },
    ];
    expect(byLiveRow({ a: "first", b: "second" }, runners)).toEqual({
      t1: "first",
    });
  });

  it("keeps the key of a runner the race does not list", () => {
    expect(byLiveRow({ z: "live" }, [])).toEqual({ z: "live" });
  });
});

describe("relaySizeFloor", () => {
  it("is the largest team, never under the minimum", () => {
    expect(relaySizeFloor([])).toBe(2);
    expect(relaySizeFloor([1, 3])).toBe(3);
    expect(relaySizeFloor([6])).toBe(6);
  });
});

describe("who played a zone", () => {
  const names = new Map([
    ["r1", "Alice"],
    ["r2", "Bob"],
  ]);

  it("lists the runners of a node in order, takes included", () => {
    const history = [
      { node_id: "a", igt_ms: 0, type: "spawn", runner_id: "r1" },
      {
        node_id: "b",
        igt_ms: 5000,
        type: "fog",
        runner_id: "r1",
        relay_takes: [
          { runner_id: "r2", igt_ms: 9000 },
          { runner_id: "r1", igt_ms: 9500 },
        ],
      },
      { node_id: "c", igt_ms: 12000, type: "fog", runner_id: "r1" },
    ];
    const runners = relayZoneRunners(history, names);
    expect(runners.get("a")).toEqual(["Alice"]);
    expect(runners.get("b")).toEqual(["Alice", "Bob", "Alice"]);
    expect(runners.get("c")).toEqual(["Alice"]);
  });

  it("names a run of holders, skipping strangers and the repeats they leave", () => {
    expect(relayRunnerNames(["r1", "ghost", "r1", "r2"], names)).toEqual([
      "Alice",
      "Bob",
    ]);
    expect(relayRunnerNames(["ghost"], names)).toEqual([]);
    expect(relayRunnerNames([], names)).toEqual([]);
  });

  it("a self-retake adds no runner", () => {
    const history = [
      {
        node_id: "b",
        igt_ms: 0,
        type: "fog",
        runner_id: "r1",
        relay_takes: [{ runner_id: "r1", igt_ms: 9000 }],
      },
    ];
    expect(relayZoneRunners(history, names).get("b")).toEqual(["Alice"]);
  });

  it("an old history names nobody", () => {
    const history = [{ node_id: "a", igt_ms: 0 }];
    expect(relayZoneRunners(history, names).size).toBe(0);
    expect(relayZoneRunners(null, names).size).toBe(0);
  });

  it("a take followed by the receiver's re-entry of the node counts once", () => {
    const history = [
      { node_id: "x", igt_ms: 0, type: "spawn", runner_id: "r1" },
      {
        node_id: "x",
        igt_ms: 5000,
        type: "fog",
        runner_id: "r1",
        relay_takes: [{ runner_id: "r2", igt_ms: 9000 }],
      },
      { node_id: "x", igt_ms: 9100, type: "fog", runner_id: "r2" },
    ];
    expect(relayZoneRunners(history, names).get("x")).toEqual(["Alice", "Bob"]);
    expect(relaySharedZones(history, names)).toEqual([
      { nodeId: "x", runners: ["Alice", "Bob"], distinct: 2 },
    ]);
  });

  it("a history from before the take record names both runners", () => {
    const history = [
      { node_id: "x", igt_ms: 5000, type: "fog", runner_id: "r1" },
      { node_id: "x", igt_ms: 9100, type: "fog", runner_id: "r2" },
    ];
    expect(relayZoneRunners(history, names).get("x")).toEqual(["Alice", "Bob"]);
  });

  it("skips an entry whose own runner is not a member", () => {
    const history = [
      { node_id: "x", igt_ms: 0, type: "fog", runner_id: "ghost" },
      { node_id: "y", igt_ms: 1000, type: "fog", runner_id: "r1" },
    ];
    const runners = relayZoneRunners(history, names);
    expect(runners.has("x")).toBe(false);
    expect(runners.get("y")).toEqual(["Alice"]);
  });

  it("skips unknown ids and never reads a backtrack's runner", () => {
    const history = [
      { node_id: "a", igt_ms: 0, type: "fog", runner_id: "r1" },
      {
        node_id: "b",
        igt_ms: 1000,
        type: "fog",
        runner_id: "r1",
        relay_takes: [{ runner_id: "ghost", igt_ms: 2000 }],
      },
      { node_id: "a", igt_ms: 3000, type: "backtrack", runner_id: "r2" },
    ];
    const runners = relayZoneRunners(history, names);
    expect(runners.get("b")).toEqual(["Alice"]);
    expect(runners.get("a")).toEqual(["Alice"]);
  });
});

describe("relaySharedZones", () => {
  const names = new Map([
    ["r1", "Alice"],
    ["r2", "Bob"],
  ]);

  it("lists only zones played by two distinct runners, counting each once", () => {
    const history = [
      { node_id: "a", igt_ms: 0, type: "spawn", runner_id: "r1" },
      {
        node_id: "b",
        igt_ms: 5000,
        type: "fog",
        runner_id: "r1",
        relay_takes: [
          { runner_id: "r2", igt_ms: 9000 },
          { runner_id: "r1", igt_ms: 9500 },
        ],
      },
      { node_id: "c", igt_ms: 12000, type: "fog", runner_id: "r1" },
    ];
    expect(relaySharedZones(history, names)).toEqual([
      { nodeId: "b", runners: ["Alice", "Bob", "Alice"], distinct: 2 },
    ]);
  });

  it("a solo history, a self-retake and a missing history have none", () => {
    const retake = [
      {
        node_id: "b",
        igt_ms: 0,
        type: "fog",
        runner_id: "r1",
        relay_takes: [{ runner_id: "r1", igt_ms: 9000 }],
      },
    ];
    expect(relaySharedZones(retake, names)).toEqual([]);
    expect(relaySharedZones([{ node_id: "a", igt_ms: 0 }], names)).toEqual([]);
    expect(relaySharedZones(null, names)).toEqual([]);
  });
});

describe("relayPathHistory", () => {
  const steps = (history: readonly { node_id: string; type?: string }[]) =>
    history.map((e) => `${e.node_id}:${e.type}`);

  it("puts the team back at the restart zone when the giver had moved away", () => {
    // The giver reached the Roundtable Hold (the start node) just before the
    // flip; the receiver then re-entered the restart zone.
    const history = [
      { node_id: "s", igt_ms: 0, type: "spawn", runner_id: "r1" },
      {
        node_id: "x",
        igt_ms: 5000,
        type: "fog",
        runner_id: "r1",
        relay_takes: [{ runner_id: "r2", igt_ms: 9000 }],
      },
      { node_id: "s", igt_ms: 8000, type: "backtrack", runner_id: "r1" },
      { node_id: "x", igt_ms: 9100, type: "fog", runner_id: "r2" },
      { node_id: "y", igt_ms: 12000, type: "fog", runner_id: "r2" },
    ];
    expect(steps(relayPathHistory(history))).toEqual([
      "s:spawn",
      "x:fog",
      "s:backtrack",
      "x:backtrack",
      "x:fog",
      "y:fog",
    ]);
  });

  it("restarts at the spawn before any gate, ahead of the receiver's first zone", () => {
    const history = [
      { node_id: "s", igt_ms: 0, type: "spawn", runner_id: "r1" },
      { node_id: "t", igt_ms: 3000, type: "backtrack", runner_id: "r1" },
      { node_id: "y", igt_ms: 9000, type: "fog", runner_id: "r2" },
    ];
    expect(steps(relayPathHistory(history))).toEqual([
      "s:spawn",
      "t:backtrack",
      "s:backtrack",
      "y:fog",
    ]);
  });

  it("restarts at the giver's last gate, not at a zone the receiver backtracked to", () => {
    const history = [
      { node_id: "x", igt_ms: 0, type: "fog", runner_id: "r1" },
      { node_id: "s", igt_ms: 1000, type: "backtrack", runner_id: "r1" },
      { node_id: "x", igt_ms: 2000, type: "fog", runner_id: "r2" },
      { node_id: "p", igt_ms: 3000, type: "backtrack", runner_id: "r2" },
      { node_id: "y", igt_ms: 4000, type: "fog", runner_id: "r1" },
    ];
    expect(steps(relayPathHistory(history))).toEqual([
      "x:fog",
      "s:backtrack",
      "x:backtrack",
      "x:fog",
      "p:backtrack",
      "x:backtrack",
      "y:fog",
    ]);
  });

  it("hands back the history itself when every take finds the team in place", () => {
    const reentry = [
      { node_id: "x", igt_ms: 0, type: "fog", runner_id: "r1" },
      { node_id: "x", igt_ms: 1000, type: "fog", runner_id: "r2" },
      { node_id: "y", igt_ms: 2000, type: "fog", runner_id: "r1" },
    ];
    expect(relayPathHistory(reentry)).toBe(reentry);
  });

  it("leaves a history without runners alone, a solo one included", () => {
    // No runner, no take: a backtrack then a gate stays a path to bridge.
    const solo = [
      { node_id: "x", igt_ms: 0, type: "fog" },
      { node_id: "s", igt_ms: 1000, type: "backtrack" },
      { node_id: "y", igt_ms: 2000, type: "fog" },
    ];
    expect(relayPathHistory(solo)).toBe(solo);
    const empty: { node_id: string; igt_ms: number }[] = [];
    expect(relayPathHistory(empty)).toBe(empty);
  });
});

describe("relay seats", () => {
  const history: ZoneHistoryEntry[] = [
    { node_id: "a", igt_ms: 0, runner_id: "p1" },
    {
      node_id: "b",
      igt_ms: 10,
      runner_id: "p1",
      relay_takes: [{ runner_id: "p2", igt_ms: 20 }],
    },
  ];

  it("keys a team seat the way the server names its row", () => {
    expect(relaySeatKey("0123456789ab-cdef-0000-0000-000000000000")).toBe(
      "team-01234567",
    );
  });

  it("finds the last runner in play order, takes included", () => {
    expect(relayLastRunnerId(history)).toBe("p2");
  });

  it("ignores a backtrack when finding the last runner", () => {
    expect(
      relayLastRunnerId([
        ...history,
        { node_id: "a", igt_ms: 30, runner_id: "p3", type: "backtrack" },
      ]),
    ).toBe("p2");
  });

  it("has no last runner without history", () => {
    expect(relayLastRunnerId(null)).toBeNull();
    expect(relayLastRunnerId([])).toBeNull();
  });

  const row = (holder: string | null) => ({
    relay_holder_id: holder,
    zone_history: history,
  });

  it("seats the holder whatever the race status", () => {
    for (const status of ["setup", "running", "finished"]) {
      expect(relaySeatRunnerId(row("p9"), status, "p1")).toBe("p9");
    }
  });

  it("seats the first runner in setup", () => {
    expect(relaySeatRunnerId(row(null), "setup", "p7")).toBe("p7");
    expect(relaySeatRunnerId(row(null), "setup", null)).toBeNull();
  });

  it("keeps the last runner who played once nobody holds the baton", () => {
    expect(relaySeatRunnerId(row(null), "running", "p1")).toBe("p2");
    expect(relaySeatRunnerId(row(null), "finished", "p1")).toBe("p2");
  });
});

describe("relayRosterLines", () => {
  const roster = (over: Partial<WsParticipant> = {}, disqualified = false) =>
    relayRosterLines(
      teamRow({
        relay_members: [
          member({ participant_id: "a", name: "Kiofto", zones: 3 }),
          member({ participant_id: "b", name: "Ugo", zones: 1, online: false }),
        ],
        ...over,
      }),
      disqualified,
    );

  it("marks the holder as playing and keeps the members' order", () => {
    const lines = roster();
    expect(lines.map((l) => [l.participantId, l.state])).toEqual([
      ["a", "playing"],
      ["b", "waiting"],
    ]);
    expect(lines[0].label).toBe("Holding the baton");
    expect(lines[1]).toMatchObject({ name: "Ugo", zones: 1, online: false });
  });

  it("carries the row's cap on every line", () => {
    expect(roster({ relay_cap: 7 }).map((l) => l.cap)).toEqual([7, 7]);
    expect(roster({ relay_cap: null }).map((l) => l.cap)).toEqual([null, null]);
  });

  it("names a member put out with a disqualified team", () => {
    const lines = roster(
      {
        status: "disqualified",
        relay_holder_id: null,
        relay_members: [member({ participant_id: "a", status: "abandoned" })],
      },
      true,
    );
    expect(lines[0]).toMatchObject({
      state: "out",
      label: "Out: team disqualified",
    });
  });

  it("gives a solo row no roster", () => {
    expect(roster({ relay_members: null })).toEqual([]);
    expect(roster({ relay_members: undefined })).toEqual([]);
  });
});

describe("relaySeatCard", () => {
  const TEAM_ID = "abcdef12-0000-4000-8000-000000000000";
  const race = {
    relay_teams: [
      { id: TEAM_ID, first_runner_id: "b" } as unknown as RelayTeam,
    ],
    participants: [
      { id: "a", user: { twitch_avatar_url: "a.png" } },
      { id: "b", user: { twitch_avatar_url: "b.png" } },
    ] as unknown as RaceDetail["participants"],
  };
  const row = (over: Partial<WsParticipant> = {}) =>
    teamRow({
      twitch_username: "team-abcdef12",
      relay_members: [
        member({ participant_id: "a", name: "Kiofto" }),
        member({ participant_id: "b", name: "Ugo" }),
      ],
      ...over,
    });

  it("shows the holder: their name, their avatar and the roster", () => {
    const card = relaySeatCard(row(), race, "running")!;
    expect(card).toMatchObject({
      runnerId: "a",
      runnerName: "Kiofto",
      avatarUrl: "a.png",
    });
    expect(card.roster.map((l) => l.participantId)).toEqual(["a", "b"]);
  });

  it("shows the team's first runner before the start", () => {
    const card = relaySeatCard(
      row({ status: "registered", relay_holder_id: null }),
      race,
      "setup",
    )!;
    expect(card).toMatchObject({
      runnerId: "b",
      runnerName: "Ugo",
      avatarUrl: "b.png",
    });
  });

  it("has no avatar for a member the REST race does not list yet", () => {
    const card = relaySeatCard(
      row({
        relay_holder_id: "c",
        relay_members: [member({ participant_id: "c", name: "Late" })],
      }),
      race,
      "running",
    )!;
    expect(card).toMatchObject({ runnerName: "Late", avatarUrl: null });
  });

  it("puts the roster of a disqualified team out with it", () => {
    const card = relaySeatCard(
      row({
        status: "disqualified",
        relay_holder_id: null,
        relay_members: [member({ participant_id: "a", status: "abandoned" })],
      }),
      race,
      "running",
    )!;
    expect(card.roster[0].label).toBe("Out: team disqualified");
  });

  it("is null on a solo row", () => {
    expect(
      relaySeatCard(row({ relay_members: null }), race, "running"),
    ).toBeNull();
  });
});

describe("relaySeatPool", () => {
  const row = (id: string, members: string[] | null) =>
    ({
      id,
      relay_members: members?.map((m) => ({ participant_id: m })) ?? null,
    }) as unknown as WsParticipant;

  it("leaves out a team without members, as the setup panel does", () => {
    const pool = relaySeatPool([
      row("empty", []),
      row("alpha", ["a"]),
      row("beta", ["b", "c"]),
    ]);
    expect(pool.map((r) => r.id)).toEqual(["alpha", "beta"]);
  });

  it("keeps every runner of a solo race", () => {
    const pool = relaySeatPool([row("a", null), row("b", null)]);
    expect(pool.map((r) => r.id)).toEqual(["a", "b"]);
  });
});
