/**
 * Relay races: teams of runners share one run, one playing at a time.
 */

import type { RaceDetail, RelayTeam } from "$lib/api";
import type { RelayMember, WsParticipant } from "$lib/websocket";
import type { ZoneHistoryEntry } from "$lib/zone-history";

export const RELAY_TEAM_SIZE_MIN = 2;
export const RELAY_TEAM_SIZE_MAX = 6;

/** Whether a team size is one the server accepts: an integer from 2 to 6
 * (a cleared number input binds `null`). */
export function isValidRelayTeamSize(size: number | null | undefined): boolean {
  return (
    typeof size === "number" &&
    Number.isInteger(size) &&
    size >= RELAY_TEAM_SIZE_MIN &&
    size <= RELAY_TEAM_SIZE_MAX
  );
}

/** The smallest team size the organizer may pick: no team may end up above
 * it, and never under the minimum. */
export function relaySizeFloor(memberCounts: Iterable<number>): number {
  return Math.max(RELAY_TEAM_SIZE_MIN, ...memberCounts);
}

/** Zones one runner may play: `ceil(total_layers / members) + 1`, as the
 * server computes it (a team with no active member counts as one). */
export function relayCap(totalLayers: number, activeMembers: number): number {
  return Math.ceil(totalLayers / Math.max(1, activeMembers)) + 1;
}

/** The cap on a runner's zones for a team size, as a sentence; null when the
 * pool gives no zone count. */
export function relayCapSentence(
  totalLayers: number | null | undefined,
  teamSize: number | null | undefined,
): string | null {
  if (!totalLayers || totalLayers <= 0) return null;
  if (!isValidRelayTeamSize(teamSize)) return null;
  return `${totalLayers} zones, teams of ${teamSize}: ${relayCap(totalLayers, teamSize as number)} zones max per runner.`;
}

/** What a team's dashed button offers the viewer: "join" the race into it,
 * "move" there from their own team, or nothing (their own team, a full team,
 * or someone who cannot register). `canRegister` is whether the viewer may
 * take a seat at all (logged in, not the caster or the non-playing organizer,
 * setup). */
export function teamSlotAction(
  team: RelayTeam,
  teamSize: number,
  viewer: { participantTeamId: string | null; canRegister: boolean },
): "join" | "move" | null {
  if (!viewer.canRegister) return null;
  if (team.member_ids.length >= teamSize) return null;
  if (viewer.participantTeamId === team.id) return null;
  return viewer.participantTeamId ? "move" : "join";
}

/** The participant count the header can show as a maximum: teams x size once
 * runners cannot create teams (the race is full when they are), never above
 * the open-registration maximum, which the server enforces either way; else
 * that maximum, else null (no maximum). */
export function relayCapacity(
  teams: RelayTeam[],
  teamSize: number,
  runnersCreateTeams: boolean,
  maxParticipants: number | null,
): number | null {
  if (runnersCreateTeams) return maxParticipants;
  const seats = teams.length * teamSize;
  return maxParticipants === null ? seats : Math.min(maxParticipants, seats);
}

/** Why a relay race cannot start yet, with the server's texts
 * (`relay_start_error`), or null. Teams with no member are ignored; each other
 * team needs its first runner "ready" (its other members need not be). */
export function relayStartBlocker(
  teams: RelayTeam[],
  statusById: Record<string, string>,
): string | null {
  const counting = teams.filter((t) => t.member_ids.length > 0);
  if (counting.length < 2) {
    return "At least 2 teams are required to start a relay race";
  }
  for (const t of counting) {
    const first = t.first_runner_id;
    if (first === null || !t.member_ids.includes(first)) {
      return `${t.name} has no first runner`;
    }
    if (statusById[first] !== "ready") {
      return `${t.name}'s first runner is not ready`;
    }
  }
  return null;
}

/** The participants grouped by team, in team order, each team's members in
 * the team's own order. A participant no team lists is left out. */
export function teamView<P extends { id: string }>(
  teams: RelayTeam[],
  participants: P[],
): { team: RelayTeam; members: P[] }[] {
  const byId = new Map(participants.map((p) => [p.id, p]));
  return teams.map((team) => ({
    team,
    members: team.member_ids.flatMap((id) => {
      const p = byId.get(id);
      return p ? [p] : [];
    }),
  }));
}

/** The value of the "New team" entry in a team select. */
export const NEW_TEAM = "new";

/** The entries of a team select for someone about to join: the teams with a
 * free slot ("Name (members/size)"), then "New team" when allowed. */
export function teamChoiceOptions(
  teams: RelayTeam[],
  teamSize: number,
  canCreate: boolean,
): { value: string; label: string }[] {
  const options = teams
    .filter((t) => t.member_ids.length < teamSize)
    .map((t) => ({
      value: t.id,
      label: `${t.name} (${t.member_ids.length}/${teamSize})`,
    }));
  if (canCreate) options.push({ value: NEW_TEAM, label: "New team" });
  return options;
}

/** The request body a select value stands for. */
export function relayChoiceFor(value: string): {
  relay_team_id?: string;
  create_team?: boolean;
} {
  return value === NEW_TEAM ? { create_team: true } : { relay_team_id: value };
}

/** A live row as the leaderboard delivers it: a runner on a solo race, a team
 * (id = team id, `relay_members` set) on a relay race. */
interface LiveRow {
  id: string;
  twitch_username: string;
  status: string;
  relay_members?: { participant_id: string; status: string }[] | null;
}

/** The viewer's own live row: on a relay race the row of the team listing
 * their participant id, else the row with their username (a solo race, whose
 * rows are not searched for a team: every live message recomputes this). */
export function ownLiveRow<R extends LiveRow>(
  rows: R[],
  participantId: string,
  username: string,
  isRelay: boolean,
): R | null {
  const team = isRelay
    ? rows.find((r) =>
        r.relay_members?.some((m) => m.participant_id === participantId),
      )
    : undefined;
  return team ?? rows.find((r) => r.twitch_username === username) ?? null;
}

/** The status that says whether the viewer's run is on: a relay member who is
 * out (abandoned, disqualified) while their team plays on is out; otherwise
 * the row's own status. */
export function ownRunStatus(
  row: LiveRow | null,
  participantId: string,
): string | undefined {
  const own = row?.relay_members?.find(
    (m) => m.participant_id === participantId,
  );
  if (own && (own.status === "abandoned" || own.status === "disqualified")) {
    return own.status;
  }
  return row?.status;
}

/** What is known per runner (a cheat detection, a disqualification reason),
 * keyed by the id of the live row that shows it: the runner's team on a relay
 * race, whose rows are teams, the runner otherwise. Teammates share a row: the
 * first entry wins. A runner the race does not list keeps their own key. */
export function byLiveRow<T>(
  byParticipant: Record<string, T>,
  participants: { id: string; relay_team_id?: string | null }[],
): Record<string, T> {
  const rowOf = new Map(participants.map((p) => [p.id, p.relay_team_id]));
  const byRow: Record<string, T> = {};
  for (const [id, value] of Object.entries(byParticipant)) {
    const row = rowOf.get(id) ?? id;
    if (!(row in byRow)) byRow[row] = value;
  }
  return byRow;
}

/** The runners of a relay race's live rows (its teams), each with their own
 * id, name and status, for what reads a row per runner. */
export function relayRunnerRows(rows: WsParticipant[]): {
  id: string;
  twitch_username: string;
  twitch_display_name: string;
  status: string;
}[] {
  return rows.flatMap((row) =>
    (row.relay_members ?? []).map((member) => ({
      id: member.participant_id,
      twitch_username: member.name,
      twitch_display_name: member.name,
      status: member.status,
    })),
  );
}

/** Whether a replacement of the live rows needs the REST race re-fetched.
 * A solo race: when the runner ids differ from the REST ones. A relay race in
 * setup: always (every team change is broadcast, and the rows hold teams, not
 * the team list). A relay race otherwise: when the members the teams list
 * differ from the REST participants. Nothing before the race has loaded. */
export function needsRaceRefetch(input: {
  isRelay: boolean;
  raceStatus: string;
  loaded: boolean;
  rows: { id: string; relay_members?: { participant_id: string }[] | null }[];
  restIds: string[];
}): boolean {
  const { isRelay, raceStatus, loaded, rows, restIds } = input;
  if (isRelay && raceStatus === "setup") return loaded;
  if (rows.length === 0) return false;
  const liveIds = new Set(
    isRelay
      ? rows.flatMap((r) =>
          (r.relay_members ?? []).map((m) => m.participant_id),
        )
      : rows.map((r) => r.id),
  );
  const rest = new Set(restIds);
  return liveIds.size !== rest.size || [...liveIds].some((id) => !rest.has(id));
}

/** Folds a stream of requests into few runs of `run`: one `delayMs` after the
 * first request of a burst (the delay is never pushed back, so a steady
 * stream cannot starve it), and never two at once: requests made while a run
 * is in flight get one more run after it. `run` reports its own failures.
 * `cancel` drops what is owed; a run in flight ends on its own. */
export function coalesced(
  run: () => Promise<unknown>,
  delayMs: number,
): { request: () => void; cancel: () => void } {
  let timer: ReturnType<typeof setTimeout> | null = null;
  let running = false;
  let owed = false;

  function request() {
    if (timer === null) timer = setTimeout(fire, delayMs);
  }

  function fire() {
    timer = null;
    if (running) {
      owed = true;
      return;
    }
    running = true;
    // Inside a promise: a run that throws outright ends like one that rejects.
    new Promise((resolve) => resolve(run()))
      .catch(() => {})
      .finally(() => {
        running = false;
        if (owed) {
          owed = false;
          request();
        }
      });
  }

  function cancel() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    owed = false;
  }

  return { request, cancel };
}

/** The second line of a playing team's row. Unfolded, the member list names
 * the holder, so the line is the zone alone (null without one); folded, it
 * names the holder again: "<holder>, <zone>", or "<holder>" without a zone.
 * "Baton free" when nobody holds the baton, folded or not. The connection is
 * never written: the dots carry it. Null for a row that is not a team and for
 * a team that is not playing. */
export function relayHolderLine(
  row: WsParticipant,
  zone: string | null,
  folded: boolean,
): string | null {
  if (!row.relay_members || row.status !== "playing") return null;
  if (!row.relay_holder) return "Baton free";
  if (!folded) return zone;
  return zone ? `${row.relay_holder}, ${zone}` : row.relay_holder;
}

export type RelayMemberState =
  | "playing"
  | "waiting"
  | "out"
  | "ready"
  | "finished";

/** Where a member stands in their team: out (abandoned or disqualified,
 * whatever the team does), finished, the holder playing, ready (before the
 * start), else waiting for the baton. */
export function relayMemberState(
  member: RelayMember,
  holderId: string | null | undefined,
): RelayMemberState {
  if (member.status === "abandoned" || member.status === "disqualified") {
    return "out";
  }
  if (member.status === "finished") return "finished";
  if (holderId != null && member.participant_id === holderId) return "playing";
  if (member.status === "ready") return "ready";
  return "waiting";
}

/** The tooltip and accessible name of a member's state icon. The connection
 * is not part of it: the dot before the name carries it. When a team is
 * disqualified the server puts its members still in as abandoned, so on a
 * disqualified team an abandoned member reads as out with the team. */
export function relayMemberLabel(
  member: RelayMember,
  holderId: string | null | undefined,
  teamDisqualified = false,
): string {
  switch (relayMemberState(member, holderId)) {
    case "playing":
      return "Holding the baton";
    case "waiting":
      return "Waiting for the baton";
    case "ready":
      return "Ready";
    case "finished":
      return "Finished";
    case "out":
      if (member.status === "disqualified") return "Out: disqualified";
      return teamDisqualified ? "Out: team disqualified" : "Out: abandoned";
  }
}

/** One member line of a team's roster on a cast card. */
export interface RelayRosterLine {
  participantId: string;
  name: string;
  state: RelayMemberState;
  /** The state icon's accessible name (`relayMemberLabel`). */
  label: string;
  zones: number;
  /** The team's quota per runner (`relay_cap`); null when the race has none. */
  cap: number | null;
  online: boolean;
}

/** A team row's roster as the cast cards draw it, members in the row's
 * order; none for a solo row. */
export function relayRosterLines(
  row: Pick<WsParticipant, "relay_members" | "relay_holder_id" | "relay_cap">,
  teamDisqualified: boolean,
): RelayRosterLine[] {
  return (row.relay_members ?? []).map((member) => ({
    participantId: member.participant_id,
    name: member.name,
    state: relayMemberState(member, row.relay_holder_id),
    label: relayMemberLabel(member, row.relay_holder_id, teamDisqualified),
    zones: member.zones,
    cap: row.relay_cap ?? null,
    online: member.online,
  }));
}

/** What a cast card shows of a seated team: the member its POV shows
 * (`relaySeatRunnerId`), named from the row and pictured from the REST race,
 * and its roster. */
export interface RelaySeatCard {
  runnerId: string | null;
  runnerName: string | null;
  /** Null for a member the REST race does not list yet, until it is read
   * again. */
  avatarUrl: string | null;
  roster: RelayRosterLine[];
}

/** A seated team row's card data; null on a solo row. Reads only this row's
 * members and the REST race, never the whole field. */
export function relaySeatCard(
  row: WsParticipant,
  race: Pick<RaceDetail, "relay_teams" | "participants">,
  raceStatus: string,
): RelaySeatCard | null {
  if (!row.relay_members) return null;
  const firstRunnerId =
    race.relay_teams.find((t) => relaySeatKey(t.id) === row.twitch_username)
      ?.first_runner_id ?? null;
  const runnerId = relaySeatRunnerId(row, raceStatus, firstRunnerId);
  return {
    runnerId,
    runnerName:
      row.relay_members.find((m) => m.participant_id === runnerId)?.name ??
      null,
    avatarUrl:
      race.participants.find((p) => p.id === runnerId)?.user
        .twitch_avatar_url ?? null,
    roster: relayRosterLines(row, row.status === "disqualified"),
  };
}

/** The rules line of a relay race: zones in the seed, team size, and the cap
 * of a full team (a smaller team's cap is higher); each part is dropped when
 * the race does not give it. */
export function relayRuleLine(
  totalLayers: number | null | undefined,
  teamSize: number | null | undefined,
  cap: number | null | undefined,
): string {
  const parts: string[] = [];
  if (totalLayers) parts.push(`${totalLayers} zones`);
  if (teamSize) parts.push(`teams of ${teamSize}`);
  if (cap) {
    parts.push(
      `${cap} zones max per runner on a full team (higher on a smaller one)`,
    );
  }
  return `Relay: ${parts.join(", ")}.`;
}

/** Participant id to name, for the members of a relay team. */
export function relayNames(
  members: readonly RelayMember[],
): Map<string, string> {
  return new Map(members.map((m) => [m.participant_id, m.name]));
}

/** The runners of a team in play order, one step per non-backtrack entry: the
 * entry's `runner_id` (a backtrack goes back to a zone already played, so it
 * says nothing about who played), then the runners who took the baton in it.
 * Ids absent from `names` are skipped; consecutive duplicates collapse. */
function relaySteps(
  history: readonly ZoneHistoryEntry[],
  names: ReadonlyMap<string, string>,
  visit: (nodeId: string, name: string) => void,
): void {
  for (const entry of history) {
    if (entry.type === "backtrack") continue;
    const own = entry.runner_id ? names.get(entry.runner_id) : undefined;
    if (own !== undefined) visit(entry.node_id, own);
    for (const take of entry.relay_takes ?? []) {
      const name = names.get(take.runner_id);
      if (name !== undefined) visit(entry.node_id, name);
    }
  }
}

/** The seat key of a team: the `twitch_username` its live row carries, which
 * the server writes as `team-` and the first 8 characters of the team id
 * (`relay_team_to_info` in `server/speedfog_racing/websocket/race/manager.py`).
 * The cast scenes seat rows by that key, so a seat can name a team before its
 * live row has arrived. */
export function relaySeatKey(teamId: string): string {
  return `team-${teamId.slice(0, 8)}`;
}

/** The rows a cast scene seats: every runner of a solo race; on a relay race
 * the teams with at least one member, as the setup panel and the OBS file
 * seat them (`relayRaceSeats`). In setup the server also keeps a team created
 * ahead with no members yet as a row; seating it would give it a hole, and
 * shift every seat after it when it drops at the start. */
export function relaySeatPool<T extends Pick<WsParticipant, "relay_members">>(
  rows: T[],
): T[] {
  return rows.filter((r) => !r.relay_members || r.relay_members.length > 0);
}

/** The last runner of a team in play order (the walk of `relaySteps`, on
 * ids): who played last, whether or not they still hold the baton. Null
 * before any entry names a runner. */
export function relayLastRunnerId(
  history: readonly ZoneHistoryEntry[] | null | undefined,
): string | null {
  let last: string | null = null;
  for (const entry of history ?? []) {
    if (entry.type === "backtrack") continue;
    if (entry.runner_id) last = entry.runner_id;
    for (const take of entry.relay_takes ?? []) last = take.runner_id;
  }
  return last;
}

/** The member a cast seat shows for its team: the holder; in setup, the
 * runner who starts; otherwise (a free baton, a team finished or out) the
 * last runner who played, so the seat never goes blank between holders. */
export function relaySeatRunnerId(
  row: Pick<WsParticipant, "relay_holder_id" | "zone_history">,
  raceStatus: string,
  firstRunnerId: string | null,
): string | null {
  if (row.relay_holder_id) return row.relay_holder_id;
  if (raceStatus === "setup") return firstRunnerId;
  return relayLastRunnerId(row.zone_history);
}

/** The names of a run of holders (participant ids in play order): ids absent
 * from `names` are skipped and the repeats that leaves collapse. */
export function relayRunnerNames(
  ids: readonly string[],
  names: ReadonlyMap<string, string>,
): string[] {
  const out: string[] = [];
  for (const id of ids) {
    const name = names.get(id);
    if (name !== undefined && out[out.length - 1] !== name) out.push(name);
  }
  return out;
}

/** For each node, the names of the runners who played it, in order. A node
 * with no known runner is absent. */
export function relayZoneRunners(
  history: readonly ZoneHistoryEntry[] | null | undefined,
  names: ReadonlyMap<string, string>,
): Map<string, string[]> {
  const out = new Map<string, string[]>();
  relaySteps(history ?? [], names, (nodeId, name) => {
    const list = out.get(nodeId) ?? [];
    if (list[list.length - 1] !== name) list.push(name);
    out.set(nodeId, list);
  });
  return out;
}

/** The nodes where two or more distinct runners played, with the runners in
 * play order (a runner who came back is listed again: "Alice, Bob, Alice"),
 * and the count of distinct ones, in the order the zones were first played. */
export function relaySharedZones(
  history: readonly ZoneHistoryEntry[] | null | undefined,
  names: ReadonlyMap<string, string>,
): { nodeId: string; runners: string[]; distinct: number }[] {
  const out: { nodeId: string; runners: string[]; distinct: number }[] = [];
  for (const [nodeId, runners] of relayZoneRunners(history, names)) {
    const distinct = new Set(runners).size;
    if (distinct >= 2) out.push({ nodeId, runners, distinct });
  }
  return out;
}

/** A team's history as the map draws its path. A take warps the new holder
 * to the restart zone, the node of the last non-backtrack entry (as the server
 * picks it), wherever the team stood: when the entry before the first one of
 * a new runner is elsewhere (a giver who reached the Roundtable Hold before
 * the flip), a backtrack entry of the restart zone goes in between, so the
 * path jumps back there instead of bridging a fog path from where the giver
 * stood. That relies on the caller keeping the type of the first entry of a
 * run of one node, as the map's dedup loops do: the inserted backtrack, not
 * the receiver's re-entry fog after it. The history itself when nothing goes
 * in (one without runners, a solo one included). A runner taking their own
 * baton back is not seen. */
export function relayPathHistory(
  history: readonly ZoneHistoryEntry[],
): readonly ZoneHistoryEntry[] {
  let out: ZoneHistoryEntry[] | null = null;
  let restart: ZoneHistoryEntry | undefined;
  let prev: ZoneHistoryEntry | undefined;
  for (let i = 0; i < history.length; i++) {
    const entry = history[i];
    if (
      restart !== undefined &&
      prev?.runner_id &&
      entry.runner_id &&
      entry.runner_id !== prev.runner_id &&
      prev.node_id !== restart.node_id
    ) {
      out ??= history.slice(0, i);
      out.push({
        node_id: restart.node_id,
        igt_ms: entry.igt_ms,
        type: "backtrack",
      });
    }
    out?.push(entry);
    if (entry.type !== "backtrack") restart = entry;
    prev = entry;
  }
  return out ?? history;
}
