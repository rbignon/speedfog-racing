<script lang="ts">
  // A race's own intro, pause and end (see "Talk and the slates on a race"
  // in docs/CAST_OVERLAYS.md): the race's words in the slate hero, over its
  // field, live, on the URL's delay.
  import { raceStore } from "$lib/stores/race.svelte";
  import { sceneStatus } from "$lib/cast/scene-status.svelte";
  import { sceneLayout } from "$lib/cast/layout";
  import { castRace } from "$lib/cast/race.svelte";
  import { raceSlateEnd } from "$lib/cast/slates";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastRaceEvening from "$lib/components/cast/CastRaceEvening.svelte";
  import CastSlateHero from "$lib/components/cast/CastSlateHero.svelte";

  let { data } = $props();
  let params = $derived(data.castParams);
  let hero = $derived(sceneLayout(data.scene).panels.hero);

  // The REST race, read again when the field changes: the end slate's
  // avatars.
  const rest = castRace(() => data.race);
  let race = $derived(rest.current);

  // "setup" until the start countdown is over: see sceneStatus.
  const shownStatus = sceneStatus(() => ({
    status: raceStore.race?.status ?? data.race.status,
    startedAt: raceStore.race?.started_at ?? data.race.started_at,
    delayMs: params.delayMs,
  }));
  let raceStatus = $derived(shownStatus.current);

  // A rename or a new start time made after the scene loaded comes with
  // race_info_update (see CastRaceEvening's own).
  let live = $derived(raceStore.race?.id === race.id ? raceStore.race : null);
  let scheduledAt = $derived(
    live ? (live.scheduled_at ?? null) : race.scheduled_at,
  );
  // The intro counts down to the scheduled start until the race starts (as
  // the delayed feed shows it): the band below shows it live from then on.
  let start = $derived(
    raceStatus === "setup" && scheduledAt
      ? { date: scheduledAt, timeSet: true }
      : null,
  );
  let avatars = $derived(
    new Map(race.participants.map((p) => [p.id, p.user.twitch_avatar_url])),
  );
  let end = $derived(
    data.scene === "end"
      ? raceSlateEnd(raceStore.leaderboard, raceStatus, avatars)
      : null,
  );
</script>

<CastPlate scene={data.scene}>
  <CastRaceEvening scene={data.scene} {race} {raceStatus}>
    <CastSlateHero
      scene={data.scene}
      rect={hero}
      title={live?.name ?? race.name}
      label={race.pool_display_name ?? race.pool_name ?? ""}
      kind={race.relay_team_size != null ? "Relay" : null}
      partnerName={data.partnerName}
      {start}
      {end}
      fitTitle
    />
  </CastRaceEvening>
</CastPlate>
