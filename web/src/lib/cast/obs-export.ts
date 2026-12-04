/**
 * What the setup panel feeds the OBS collection generator (`./obs`): the
 * runners each file seats, its file name, and the download itself.
 */

import type { EventFieldSlot, RaceDetail, User } from "$lib/api";
import { NO_RUNNER } from "$lib/events";
import type { ObsRunner } from "./obs";
import { resolveSlots } from "./params";
import { relaySeatKey } from "$lib/relay";

/** The talk scene's stage a race attached to an event names in its slot
 * (`<stage>:<n>`, a showcase's key the same way). A qualifier slot
 * (`qualifier:<mode>:<n>`) names none: talk introduces playoff evenings. */
export function stageKeyOf(slot: string | null): string {
  if (!slot || slot.startsWith("qualifier:")) return "";
  const end = slot.lastIndexOf(":");
  return end < 0 ? "" : slot.slice(0, end);
}

function runnerOf(user: User): ObsRunner {
  return {
    username: user.twitch_username,
    name: user.twitch_display_name || user.twitch_username,
  };
}

/** The race's seats as its scenes would fill them: the pins, then the
 * runners nobody pinned in join order, the same `resolveSlots` the panel's
 * "(auto: ...)" options name. */
export function raceSeats(
  race: RaceDetail,
  pins: (string | null)[],
): (ObsRunner | null)[] {
  const pool = race.participants.map((p) => ({
    twitch_username: p.user.twitch_username,
    color_index: p.color_index,
    runner: runnerOf(p.user),
  }));
  return resolveSlots(pool, pins).map((p) => p?.runner ?? null);
}

/** A relay race's seats: its teams with at least one member, seated like
 * runners (`resolveSlots`: the pins by the team's seat key, then the others
 * in creation order, `color_index`). */
export function relayRaceSeats(
  race: RaceDetail,
  pins: (string | null)[],
): (ObsRunner | null)[] {
  const pool = race.relay_teams
    .filter((t) => t.member_ids.length > 0)
    .map((t) => ({
      twitch_username: relaySeatKey(t.id),
      color_index: t.color_index,
      runner: { username: relaySeatKey(t.id), name: t.name },
    }));
  return resolveSlots(pool, pins).map((p) => p?.runner ?? null);
}

/** A stage's seats from its declared field, the same for every race of the
 * stage: the pins, then the field in its own order. A seat with no runner
 * yet seats nobody, nor does a forfeited one (its runner races none of the
 * stage's races). */
export function stageSeats(
  field: EventFieldSlot[],
  pins: (string | null)[],
): (ObsRunner | null)[] {
  const pool = field.flatMap((slot, i) =>
    slot.user && !slot.forfeited
      ? [
          {
            twitch_username: slot.user.twitch_username,
            color_index: i,
            runner: runnerOf(slot.user),
          },
        ]
      : [],
  );
  return resolveSlots(pool, pins).map((p) => p?.runner ?? null);
}

/** The pair the duel holes seat, under the same resolution as `seatsFor`
 * (`raceSeats` or `stageSeats` over the file's runners), over POV 1 and 2's
 * pins alone: the duel scene reads only p1 and p2, and the panel's duel
 * holes name their auto runners the same way, so a runner pinned in POV 3
 * or 4 can auto-fill a duel hole. The collection's duel above four runners. */
export function duelHoleSeats(
  seatsFor: (pins: (string | null)[]) => (ObsRunner | null)[],
  pins: (string | null)[],
): (ObsRunner | null)[] {
  return seatsFor(pins.slice(0, 2)).slice(0, 2);
}

/** Whether no seat of the field still waits for its runner (a fed seat
 * gets one once its source stage is over). A forfeited seat is settled, as
 * is a "No runner" seat: nobody will ever take either. */
export function stageFieldSettled(field: EventFieldSlot[]): boolean {
  return field.every((slot) => slot.user !== null || slot.label === NO_RUNNER);
}

/** How many runners the stage races, for the duel rule: every seat but a
 * forfeited one and a "No runner" one; a seat still waiting for its runner
 * counts, since a runner will take it. */
export function stageFieldSize(field: EventFieldSlot[]): number {
  return field.filter((slot) => !slot.forfeited && slot.label !== NO_RUNNER)
    .length;
}

/** `speedfog-<event>-<stage>.json` for a match; for a race,
 * `speedfog-<event>-<stage>-<n>.json` on a stage or showcase slot, else
 * `speedfog-race-<first 8 characters of its id>.json`. */
export function obsFileName(kind: "race" | "match", race: RaceDetail): string {
  const stage = stageKeyOf(race.event_slot);
  if (!stage || !race.event_slug || !race.event_slot) {
    return `speedfog-race-${race.id.slice(0, 8)}.json`;
  }
  if (kind === "match") return `speedfog-${race.event_slug}-${stage}.json`;
  const n = race.event_slot.slice(stage.length + 1);
  return `speedfog-${race.event_slug}-${stage}-${n}.json`;
}

/** Save `data` as a pretty-printed JSON file, as OBS writes its own. */
export function downloadJson(fileName: string, data: unknown): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
