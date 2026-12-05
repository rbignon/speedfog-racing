/** What the intro and end slates compute from their stage. */

import type { EventShowcase, EventStage, EventStageEntry } from "$lib/api";
import { PLAYER_COLORS } from "$lib/dag/constants";
import { formatEventDay, stageGoesOn } from "$lib/events";
import { formatIgt } from "$lib/utils/training";
import type { WsParticipant } from "$lib/websocket";
import { formatStartsIn } from "./clock";

export interface SlateClock {
  /** The small caption above the text ("Starts in"), when it has one. */
  label: string | null;
  text: string;
}

/**
 * The intro's line under the stage at `nowMs`: a countdown to the stage's
 * start, "Starting soon" once that start has passed, the day alone while only
 * the day is set (the date then stands at noon UTC, which no countdown should
 * aim at), nothing without a date.
 */
export function introClock(
  date: string | null,
  timeSet: boolean,
  nowMs: number,
): SlateClock | null {
  if (!date) return null;
  if (!timeSet) return { label: null, text: formatEventDay(date) };
  const ms = Date.parse(date) - nowMs;
  return ms > 0
    ? { label: "Starts in", text: formatStartsIn(ms) }
    : { label: null, text: "Starting soon" };
}

export interface EndHeadline {
  title: "Qualified" | "Champion" | "Winner";
  /** The stage is still being raced: the runners can still change. */
  provisional: boolean;
  /** Who the end slate puts up front, each with the stage their place goes
   * on to (null when none does). */
  runners: { entry: EventStageEntry; next: string | null }[];
}

type EndStage = Pick<
  EventStage | EventShowcase,
  "kind" | "advance" | "complete" | "settled_results"
>;

/**
 * The end slate's runners, from the finished races' standings: the runners
 * going on (`advance` of them, by the standings panel's own rule, so the two
 * never disagree), or, on a stage nobody goes on from, its winner alone: the
 * champion of a final, the winner of anything else (a showcase).
 */
export function endHeadline(
  stage: EndStage,
  nextLabels: (string | null)[],
): EndHeadline {
  const results = stage.settled_results;
  const provisional = !stage.complete && results.length > 0;
  if (stage.advance === null) {
    return {
      title: stage.kind === "final" ? "Champion" : "Winner",
      provisional,
      runners: results.slice(0, 1).map((entry) => ({ entry, next: null })),
    };
  }
  const { advance, complete } = stage;
  return {
    title: "Qualified",
    provisional,
    runners: results.flatMap((entry, i) =>
      stageGoesOn(entry, i, advance, complete)
        ? [{ entry, next: nextLabels[i] ?? null }]
        : [],
    ),
  };
}

/** One runner, or one relay team, up front on the end slate. */
export interface SlateHeadliner {
  key: string;
  name: string;
  /** The equipped name template (`equipped_name_template_id`), null for
   * none. */
  templateId: string | null;
  /** A relay team's color, for its name; null otherwise. */
  color: string | null;
  avatarUrl: string | null;
  /** Points on an event stage, the finish IGT on a race. */
  value: string;
  /** The stage their place goes on to, on an event stage. */
  chip: string | null;
  /** A relay team's members, pictured under its name; empty otherwise. */
  members: { key: string; name: string; avatarUrl: string | null }[];
}

/** The end slate's line ("Qualified", "Winner"...) and who stands under
 * it. */
export interface SlateEnd {
  title: string;
  /** The runners can still change: a "Provisional" eyebrow. */
  provisional: boolean;
  headliners: SlateHeadliner[];
}

/**
 * The font size that fits a one-line title measured `measured` wide at
 * `base` into `available`: `base` while it fits, else shrunk in proportion,
 * never under `min` (past it, the title's ellipsis cuts it). A title not
 * measured yet (0) keeps `base`.
 */
export function fitFontSize(
  available: number,
  measured: number,
  base: number,
  min: number,
): number {
  if (measured <= 0 || measured <= available) return base;
  return Math.max(min, Math.floor((base * available) / measured));
}

/** An event stage's end slate (`endHeadline`): the runners going on, each
 * with their points and the stage their place goes on to. */
export function eventSlateEnd(
  stage: EndStage,
  nextLabels: (string | null)[],
): SlateEnd {
  const { title, provisional, runners } = endHeadline(stage, nextLabels);
  return {
    title,
    provisional,
    headliners: runners.map(({ entry, next }) => ({
      key: entry.user.id,
      name: entry.user.twitch_display_name || entry.user.twitch_username,
      templateId: entry.user.equipped_name_template_id ?? null,
      color: null,
      avatarUrl: entry.user.twitch_avatar_url ?? null,
      value: String(entry.points),
      chip: next,
      members: [],
    })),
  };
}

/**
 * A race's own end slate: its winner, the first of its standings (`rows`,
 * the live leaderboard, finishers first by in-game time) once they have
 * finished, provisional until the race is over, since a runner still on the
 * course can finish under that time; nobody before a finish, nor when every
 * runner is out. A relay team stands with its members, `avatars` (participant
 * id to Twitch avatar, from the REST race) picturing each.
 */
export function raceSlateEnd(
  rows: WsParticipant[],
  raceStatus: string,
  avatars: ReadonlyMap<string, string | null>,
): SlateEnd {
  const first = rows[0];
  const winner = first?.status === "finished" ? first : null;
  return {
    title: "Winner",
    provisional: winner !== null && raceStatus !== "finished",
    headliners: winner ? [raceHeadliner(winner, avatars)] : [],
  };
}

function raceHeadliner(
  row: WsParticipant,
  avatars: ReadonlyMap<string, string | null>,
): SlateHeadliner {
  const name = row.twitch_display_name || row.twitch_username;
  const value = formatIgt(row.igt_ms);
  if (row.relay_members) {
    return {
      key: row.id,
      name,
      templateId: null,
      color: PLAYER_COLORS[row.color_index % PLAYER_COLORS.length],
      avatarUrl: null,
      value,
      chip: null,
      members: row.relay_members.map((m) => ({
        key: m.participant_id,
        name: m.name,
        avatarUrl: avatars.get(m.participant_id) ?? null,
      })),
    };
  }
  return {
    key: row.id,
    name,
    templateId: row.equipped_name_template_id ?? null,
    color: null,
    avatarUrl: avatars.get(row.id) ?? null,
    value,
    chip: null,
    members: [],
  };
}
