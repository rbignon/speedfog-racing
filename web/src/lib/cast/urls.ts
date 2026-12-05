import {
  isEveningScene,
  isSlateScene,
  sceneSeatCount,
  type CastSceneId,
} from "./layout";

/**
 * Everything the setup panel knows that a cast scene's URL might carry.
 * Which fields actually turn into query params depends on the scene: see
 * `buildCastUrl`.
 */
export interface CastUrlOpts {
  /** Which race's scenes these are. Required for every scene but an event
   * stage's evening scenes (talk and the slates). */
  raceId?: string;
  /** Twitch usernames wanted in POV holes 1 to 4; null (or absent) leaves
   * that hole to the scene's own join-order fallback, and "-" (`EMPTY_SEAT`)
   * keeps it empty. Ignored on metro,
   * browser and talk, which seat nobody. */
  slots?: (string | null)[];
  /** How many caster cams the desk shows: 0, 1 or 2. */
  cams: number;
  /** The two caster usernames for c1/c2; either half may be null. */
  casters?: [string | null, string | null];
  /** Delay in seconds, read by the race scenes and by the race's own evening
   * scenes. 0 means no delay and is dropped. */
  delayS?: number;
  /** Which slot (1 to 4) is the hero POV. Read only on the `focus` scene. */
  focus?: number;
  /** The event whose co-brand a race scene, or a race's own evening scene,
   * shows. Null/absent shows none. */
  event?: string | null;
  /** The event slug the evening scenes' path names, with `stageKey`, and,
   * with `stageKeyed`, the race scenes' path. Ignored otherwise. */
  eventSlug?: string;
  /** The stage key the evening scenes' path names, with `eventSlug`, and,
   * with `stageKeyed`, the race scenes' path. Ignored otherwise: an evening
   * scene without both is the race's own version. */
  stageKey?: string;
  /** Key the race scenes by the event stage instead of the race. The
   * evening scenes keep their path either way. */
  stageKeyed?: boolean;
}

/**
 * Build one cast scene's URL. The path is `/overlay/cast/race/<raceId>/<scene>`
 * for a race scene and for the race's own evening scenes (talk and the
 * slates, when `eventSlug` and `stageKey` are not both set),
 * `/overlay/cast/event/<eventSlug>/<stageKey>/<scene>` for an event stage's
 * evening scenes and for any race scene when `stageKeyed` is set. Parameters
 * are appended in a fixed order and escaped with `encodeURIComponent`:
 *
 * - race scenes (quad, focus, metro, duel, browser, teams): one p<n> per
 *   seat the scene reads (p1..p4 on quad, focus and teams, p1..p2 on duel,
 *   none on metro and browser, which seat nobody), then focus (focus scene
 *   only), then c1 and c2 when named, then event when chosen, then cams
 *   always, then delay only when it is not 0.
 * - a race's own talk: c1, c2, event, cams, delay, like a race scene that
 *   seats nobody: its band lists the race live.
 * - a race's own slates: event and delay. They show no caster and no cam.
 * - an event stage's talk: c1, c2, cams. No seating and no delay: that scene
 *   has no runner holes, and no live feed to hold back (it re-reads the
 *   event every 30 seconds, between races).
 * - an event stage's slates (intro, pause, end): nothing. They show no
 *   caster, no cam and no runner video, so the stage in the path is all they
 *   read.
 */
export function buildCastUrl(
  origin: string,
  scene: CastSceneId,
  opts: CastUrlOpts,
): string {
  const stageEvening =
    isEveningScene(scene) && !!opts.eventSlug && !!opts.stageKey;
  const slate = isSlateScene(scene);
  const path =
    stageEvening || opts.stageKeyed
      ? `/overlay/cast/event/${encodeURIComponent(opts.eventSlug ?? "")}/${encodeURIComponent(opts.stageKey ?? "")}/${scene}`
      : `/overlay/cast/race/${encodeURIComponent(opts.raceId ?? "")}/${scene}`;
  if (slate && stageEvening) {
    return `${origin}${path}`;
  }

  const params: string[] = [];

  const seats = sceneSeatCount(scene);
  (opts.slots ?? []).slice(0, seats).forEach((name, i) => {
    if (name) params.push(`p${i + 1}=${encodeURIComponent(name)}`);
  });
  if (scene === "focus" && opts.focus) {
    params.push(`focus=${opts.focus}`);
  }

  const [c1, c2] = slate ? [null, null] : (opts.casters ?? [null, null]);
  if (c1) params.push(`c1=${encodeURIComponent(c1)}`);
  if (c2) params.push(`c2=${encodeURIComponent(c2)}`);

  if (!stageEvening && opts.event) {
    params.push(`event=${encodeURIComponent(opts.event)}`);
  }

  if (!slate) params.push(`cams=${opts.cams}`);

  if (!stageEvening && opts.delayS) {
    params.push(`delay=${opts.delayS}`);
  }

  return `${origin}${path}${params.length ? `?${params.join("&")}` : ""}`;
}

/**
 * The URL of a relay team's POV page (see "Relay races" in
 * docs/CAST_OVERLAYS.md): `/overlay/cast/race/<raceId>/pov?seat=<n>`, then
 * every named seat (`p1`..`p4`, `-` included) so it seats the same team as
 * the plates, then `delay` when it is not 0, so it switches on their clock.
 */
export function buildTeamPovUrl(
  origin: string,
  opts: {
    raceId: string;
    seat: number;
    slots: (string | null)[];
    delayS?: number;
  },
): string {
  const params = [`seat=${opts.seat}`];
  opts.slots.slice(0, 4).forEach((name, i) => {
    if (name) params.push(`p${i + 1}=${encodeURIComponent(name)}`);
  });
  if (opts.delayS) params.push(`delay=${opts.delayS}`);
  return `${origin}/overlay/cast/race/${encodeURIComponent(opts.raceId)}/pov?${params.join("&")}`;
}
