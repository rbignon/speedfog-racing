import type { RelayMember, WsParticipant } from "$lib/websocket";

/** What a log row reports: a zone entered, a relay baton taken, or how the
 * runner's race ended. */
export type CastLogKind = "zone" | "baton" | "finish" | "dnf" | "dq";

/** One zone_history entry, resolved to a display name and a runner, or the
 * runner's outcome. */
export interface CastLogRow {
  id: string;
  kind: CastLogKind;
  name: string;
  colorIndex: number;
  /** The zone entered, or the one a baton was taken in; empty on an
   * outcome row. */
  zone: string;
  igtMs: number;
  deaths?: number;
  /** Relay race: the member who entered the zone, or took the baton. */
  runner?: string;
  /** A baton row: the member who held the baton before, when known and not
   * the taker. */
  giver?: string;
}

const OUTCOMES: Partial<
  Record<string, Exclude<CastLogKind, "zone" | "baton">>
> = {
  finished: "finish",
  abandoned: "dnf",
  disqualified: "dq",
};

/**
 * Flatten every participant's zone_history into a single feed, newest
 * first, capped to `limit` rows.
 *
 * `zone_history` entries carry only `node_id` and `igt_ms` (see
 * `ZoneHistoryEntry` in `$lib/zone-history`); there is no zone name on the
 * wire. `nodeNames` is the seed's own node id -> label name map (see
 * `parseDagGraph`, `DagNode.labelName`), the same one the quad and focus
 * scenes build from `raceStore.seed.graph_json`. A miss falls back to the
 * raw node id rather than an empty string: unlike a card's current-zone line
 * (which would rather show nothing than a raw id for a moment), a log row
 * that names no runner activity at all reads as broken, not as "not yet
 * resolved".
 *
 * A `zone_history` of `null` means that participant's history has not
 * arrived yet and contributes no rows.
 *
 * A runner whose race is over (finished, DNF, among them an IGT cutoff, or
 * DQ) also gets one outcome row at their own `igt_ms`: zone_history carries
 * none of these, and they are the moments a caster most needs on the feed.
 *
 * On a relay race a row is a team: a zone row names the member who entered
 * the zone (the entry's `runner_id`), and each baton taken in a zone (its
 * `relay_takes`) is a row of its own at the take's IGT, naming the taker and
 * the member who held the baton before (the entry's runner for the zone's
 * first take, the previous taker after it). A take by someone no longer in
 * `relay_members` is left out.
 */
export function buildCastLog(
  participants: (Pick<
    WsParticipant,
    | "id"
    | "twitch_username"
    | "twitch_display_name"
    | "color_index"
    | "status"
    | "igt_ms"
    | "zone_history"
  > & {
    relay_members?: Pick<RelayMember, "participant_id" | "name">[] | null;
  })[],
  nodeNames: Map<string, string>,
  limit: number,
): CastLogRow[] {
  const rows: CastLogRow[] = [];
  for (const p of participants) {
    if (!p.zone_history) continue;
    const name = p.twitch_display_name || p.twitch_username;
    const members = p.relay_members
      ? new Map(p.relay_members.map((m) => [m.participant_id, m.name]))
      : null;
    const memberName = (id: string | undefined) =>
      id ? members?.get(id) : undefined;
    const outcome = OUTCOMES[p.status];
    if (outcome) {
      rows.push({
        id: p.id,
        kind: outcome,
        name,
        colorIndex: p.color_index,
        zone: "",
        igtMs: p.igt_ms,
      });
    }
    for (const entry of p.zone_history) {
      const zone = nodeNames.get(entry.node_id) ?? entry.node_id;
      rows.push({
        id: p.id,
        kind: "zone",
        name,
        colorIndex: p.color_index,
        zone,
        igtMs: entry.igt_ms,
        deaths: entry.deaths,
        runner: memberName(entry.runner_id),
      });
      if (!members) continue;
      let holderId = entry.runner_id;
      for (const take of entry.relay_takes ?? []) {
        const giverId = holderId;
        holderId = take.runner_id;
        const runner = memberName(take.runner_id);
        if (!runner) continue;
        rows.push({
          id: p.id,
          kind: "baton",
          name,
          colorIndex: p.color_index,
          zone,
          igtMs: take.igt_ms,
          runner,
          giver: giverId !== take.runner_id ? memberName(giverId) : undefined,
        });
      }
    }
  }
  // At equal times an outcome or a take goes first: a finish lands on the
  // entry's own tick, a take on the taker's first entry's, and either is the
  // line the caster is after.
  const isZone = (r: CastLogRow) => (r.kind === "zone" ? 1 : 0);
  rows.sort((a, b) => b.igtMs - a.igtMs || isZone(a) - isZone(b));
  return rows.slice(0, limit);
}
