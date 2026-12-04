/**
 * The team POV page (`/overlay/cast/race/<id>/pov?seat=<n>`): an OBS source
 * under a relay team's POV hole that shows whoever plays for the team, by
 * switching the embedded Twitch player's channel. See "Relay races" in
 * docs/CAST_OVERLAYS.md.
 */

/** The channel a team POV shows next: the seat runner's Twitch login when it
 * is known; otherwise the channel already up stays, so a runner the page has
 * not mapped yet (a member who just joined, before the race is read again)
 * or a moment with no runner never cuts the video to nothing. */
export function nextPovLogin(
  current: string | null,
  runnerId: string | null,
  logins: ReadonlyMap<string, string>,
): string | null {
  const login = runnerId ? logins.get(runnerId) : undefined;
  return login ?? current;
}

/** The seat a team POV page follows, from its `seat` parameter: 1 to 4, or
 * null when the URL names none. */
export function parseSeat(url: URL): number | null {
  const raw = url.searchParams.get("seat");
  if (raw === null || !/^[1-4]$/.test(raw)) return null;
  return Number(raw);
}
