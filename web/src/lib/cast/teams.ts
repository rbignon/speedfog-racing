/**
 * The rows of the Teams scene (`/overlay/cast/race/<id>/teams`), one per
 * member of a seated relay team: who they are and what they have played (the
 * relay roster), then where they stand in the race. See "The Teams scene" in
 * docs/CAST_OVERLAYS.md.
 */
import type { RelayRosterMember } from "$lib/api";
import { relayRosterLines, type RelayMemberState } from "$lib/relay";
import { formatIgt } from "$lib/utils/training";
import type { WsParticipant } from "$lib/websocket";

export interface TeamColumnRow {
  participantId: string;
  name: string;
  avatarUrl: string | null;
  /** Null (like every figure) while the roster does not list the member. */
  raceCount: number | null;
  /** The best IGT in the race's pool, or "No finish yet". */
  best: string | null;
  trait: string | null;
  traitDescription: string | null;
  /** The team's first runner, before the start only. */
  starts: boolean;
  /** Before the start: the member's mod reported ready and is connected
   * now (the status alone stays "ready" after the game is closed). */
  ready: boolean;
  /** Once the race runs: the member's mod is disconnected while they still
   * play or wait. */
  offline: boolean;
  state: RelayMemberState;
  /** The state icon's accessible name; "Not ready" before the start. */
  label: string;
  zones: number;
  cap: number | null;
}

/** A seated team's rows, in its members' order. */
export function teamColumnRows(
  row: WsParticipant,
  roster: ReadonlyMap<string, RelayRosterMember>,
  raceStatus: string,
  firstRunnerId: string | null,
): TeamColumnRow[] {
  const setup = raceStatus === "setup";
  return relayRosterLines(row, row.status === "disqualified").map((line) => {
    const known = roster.get(line.participantId);
    const ready = setup && line.state === "ready" && line.online;
    // Before the start the icon says ready or not; once running, the state.
    const state: RelayMemberState =
      !setup || line.state === "out" ? line.state : ready ? "ready" : "waiting";
    return {
      participantId: line.participantId,
      name: line.name,
      avatarUrl: known?.user.twitch_avatar_url ?? null,
      raceCount: known?.race_count ?? null,
      best: known
        ? known.pool_best_ms != null
          ? formatIgt(known.pool_best_ms)
          : "No finish yet"
        : null,
      trait: known?.trait ?? null,
      traitDescription: known?.trait_description ?? null,
      starts: setup && line.participantId === firstRunnerId,
      ready,
      offline:
        !setup &&
        !line.online &&
        line.state !== "finished" &&
        line.state !== "out",
      state,
      label:
        !setup || line.state === "out"
          ? line.label
          : ready
            ? "Ready"
            : "Not ready",
      zones: line.zones,
      cap: line.cap,
    };
  });
}
