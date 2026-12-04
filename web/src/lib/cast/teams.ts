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
  ready: boolean;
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
      ready: line.state === "ready",
      state: line.state,
      label: setup && line.state !== "ready" ? "Not ready" : line.label,
      zones: line.zones,
      cap: line.cap,
    };
  });
}
