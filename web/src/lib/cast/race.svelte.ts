import { untrack } from "svelte";
import { fetchRace, type RaceDetail } from "$lib/api";
import { raceStore } from "$lib/stores/race.svelte";
import { coalesced, needsRaceRefetch } from "$lib/relay";

/**
 * The REST race a cast scene reads (`initial`, the layout's load), read again
 * on a relay race when its teams change, as the race page does
 * (`needsRaceRefetch`): a team's members, their Twitch logins and avatars and
 * its first runner live there, not on the live rows. A solo race is never
 * read again. `request` asks for a read now, for a member the scene cannot
 * name yet. Call it while the scene initialises.
 */
export function castRace(initial: () => RaceDetail): {
  readonly current: RaceDetail;
  request: () => void;
} {
  let race = $state<RaceDetail>(untrack(initial));
  const refetch = coalesced(async () => {
    try {
      const fresh = await fetchRace(race.id);
      if (fresh.id === race.id) race = fresh;
    } catch (e) {
      console.error("Failed to refresh the race:", e);
    }
  }, 250);

  $effect(() => {
    const rows = raceStore.participants;
    const need = untrack(
      () =>
        race.relay_team_size != null &&
        needsRaceRefetch({
          isRelay: true,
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
