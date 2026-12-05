<script lang="ts">
  // A race's own talk (see "Talk and the slates on a race" in
  // docs/CAST_OVERLAYS.md): the casters' cams and the lockup over the
  // race's field, live, on the URL's delay.
  import { raceStore } from "$lib/stores/race.svelte";
  import { sceneStatus } from "$lib/cast/scene-status.svelte";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastDesk from "$lib/components/cast/CastDesk.svelte";
  import CastRaceEvening from "$lib/components/cast/CastRaceEvening.svelte";

  let { data } = $props();
  let params = $derived(data.castParams);

  // "setup" until the start countdown is over: see sceneStatus.
  const shownStatus = sceneStatus(() => ({
    status: raceStore.race?.status ?? data.race.status,
    startedAt: raceStore.race?.started_at ?? data.race.started_at,
    delayMs: params.delayMs,
  }));
</script>

<CastPlate scene="talk" cams={params.cams} guides={params.guides}>
  <CastRaceEvening
    scene="talk"
    race={data.race}
    raceStatus={shownStatus.current}
  />
  <CastDesk
    scene="talk"
    cams={params.cams}
    casters={params.casters}
    partnerName={data.partnerName}
  />
</CastPlate>
