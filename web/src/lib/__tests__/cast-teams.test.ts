import { describe, expect, it } from "vitest";
import type { RelayRosterMember } from "$lib/api";
import type { RelayMember, WsParticipant } from "$lib/websocket";
import { teamColumnRows } from "$lib/cast/teams";

function member(over: Partial<RelayMember> = {}): RelayMember {
  return {
    participant_id: "a",
    name: "Kiofto",
    zones: 0,
    status: "ready",
    online: true,
    ready: false,
    validated: false,
    ...over,
  };
}

function teamRow(over: Partial<WsParticipant> = {}): WsParticipant {
  return {
    id: "t1",
    twitch_username: "team-t1",
    twitch_display_name: "Alpha",
    status: "registered",
    current_zone: null,
    current_layer: 0,
    igt_ms: 0,
    death_count: 0,
    color_index: 0,
    mod_connected: true,
    zone_history: null,
    relay_holder: null,
    relay_holder_id: null,
    relay_cap: 11,
    relay_members: [
      member({ participant_id: "a", name: "Kiofto" }),
      member({ participant_id: "b", name: "Ugo", status: "registered" }),
    ],
    ...over,
  };
}

function rosterOf(...members: Partial<RelayRosterMember>[]) {
  return new Map(
    members.map((m) => {
      const full: RelayRosterMember = {
        participant_id: "a",
        relay_team_id: "t1",
        user: {
          id: "u",
          twitch_username: "kiofto",
          twitch_display_name: "Kiofto",
          twitch_avatar_url: "a.png",
        },
        race_count: 12,
        pool_best_ms: 2_749_000,
        pool_runs: 4,
        trait: "pathfinder",
        trait_description: "Top 4% among 373 players",
        ...m,
      } as RelayRosterMember;
      return [full.participant_id, full];
    }),
  );
}

describe("teamColumnRows", () => {
  it("marks the first runner and reads who is ready before the start", () => {
    const rows = teamColumnRows(
      teamRow({
        // `ready` (relay_ready: at the Roundtable, ready to take the baton)
        // is only ever sent once the race runs.
        relay_members: [
          member({ participant_id: "a", ready: false }),
          member({ participant_id: "b", status: "registered" }),
        ],
      }),
      rosterOf({ participant_id: "a" }, { participant_id: "b" }),
      "setup",
      "b",
    );
    expect(
      rows.map((r) => [r.participantId, r.starts, r.ready, r.label]),
    ).toEqual([
      ["a", false, true, "Ready"],
      ["b", true, false, "Not ready"],
    ]);
  });

  // A runner's status stays "ready" once their mod has reported it, even
  // after the game is closed: ready also needs the mod connected.
  it("reads a member whose game is closed as not ready", () => {
    const [row] = teamColumnRows(
      teamRow({
        relay_members: [member({ participant_id: "a", online: false })],
      }),
      rosterOf({}),
      "setup",
      null,
    );
    expect([row.ready, row.state, row.label]).toEqual([
      false,
      "waiting",
      "Not ready",
    ]);
  });

  it("flags a member offline while the race runs, never one done", () => {
    const rows = teamColumnRows(
      teamRow({
        status: "playing",
        relay_holder_id: "a",
        relay_members: [
          member({ participant_id: "a", status: "playing", online: false }),
          member({ participant_id: "b", status: "playing", online: true }),
          member({ participant_id: "c", status: "finished", online: false }),
        ],
      }),
      rosterOf({}),
      "running",
      null,
    );
    expect(rows.map((r) => r.offline)).toEqual([true, false, false]);
  });

  it("drops the start mark once running and reads the state and quota", () => {
    const rows = teamColumnRows(
      teamRow({
        status: "playing",
        relay_holder_id: "b",
        relay_members: [
          member({ participant_id: "a", status: "playing", zones: 4 }),
          member({ participant_id: "b", status: "playing", zones: 1 }),
        ],
      }),
      rosterOf({ participant_id: "a" }, { participant_id: "b" }),
      "running",
      "b",
    );
    expect(
      rows.map((r) => [r.participantId, r.starts, r.state, r.zones, r.cap]),
    ).toEqual([
      ["a", false, "waiting", 4, 11],
      ["b", false, "playing", 1, 11],
    ]);
  });

  it("carries the roster's figures, the best formatted", () => {
    const [row] = teamColumnRows(teamRow(), rosterOf({}), "setup", null);
    expect(row).toMatchObject({
      avatarUrl: "a.png",
      raceCount: 12,
      best: "45:49",
      trait: "pathfinder",
      traitDescription: "Top 4% among 373 players",
    });
  });

  it("reads No finish yet without a best in the pool", () => {
    const [row] = teamColumnRows(
      teamRow(),
      rosterOf({ pool_best_ms: null, pool_runs: 1 }),
      "setup",
      null,
    );
    expect(row.best).toBe("No finish yet");
  });

  it("keeps a member the roster does not list yet, with no figures", () => {
    const rows = teamColumnRows(teamRow(), rosterOf({}), "setup", null);
    expect(rows[1]).toMatchObject({
      participantId: "b",
      name: "Ugo",
      avatarUrl: null,
      raceCount: null,
      best: null,
      trait: null,
    });
  });
});
