import { untrack } from "svelte";
import { fetchRace, type RaceDetail } from "$lib/api";
import { raceStore } from "$lib/stores/race.svelte";
import { coalesced, needsRaceRefetch } from "$lib/relay";

/**
 * The REST race a cast scene reads (`initial`, the layout's load), read again
 * when its field changes, as the race page does (`needsRaceRefetch`): a solo
 * race when its runners differ from the REST ones, a relay race when its
 * teams change. Avatars live there, and on a relay race a team's members,
 * their Twitch logins and its first runner, not on the live rows. `request`
 * asks for a read now, on a relay race, for a member the scene cannot name
 * yet. Call it while the scene initialises.
 *
 * `initial` is read reactively: a stage-following scene moves to the stage's
 * next race in place (same route, so SvelteKit keeps the page and only its
 * `data` changes), and the race shown is then that one, never a read of the
 * race before.
 */
export function castRace(initial: () => RaceDetail): {
  readonly current: RaceDetail;
  request: () => void;
} {
  // The last read, kept only while it is of the race the page shows.
  let fetched = $state<RaceDetail | null>(null);
  const race = $derived.by(() => {
    const base = initial();
    return fetched?.id === base.id ? fetched : base;
  });
  const refetch = coalesced(async () => {
    const id = untrack(() => initial().id);
    try {
      const fresh = await fetchRace(id);
      if (fresh.id === untrack(() => initial().id)) fetched = fresh;
    } catch (e) {
      console.error("Failed to refresh the race:", e);
    }
  }, 250);

  $effect(() => {
    const rows = raceStore.participants;
    const need = untrack(() =>
      needsRaceRefetch({
        isRelay: race.relay_team_size != null,
        raceStatus: raceStore.race?.status ?? race.status,
        loaded: raceStore.race !== null,
        rows,
        restIds: race.participants.map((p) => p.id),
      }),
    );
    if (need) refetch.request();
  });
  $effect(() => () => refetch.cancel());

  return {
    get current() {
      return race;
    },
    request: () => {
      if (untrack(() => race.relay_team_size) != null) refetch.request();
    },
  };
}
