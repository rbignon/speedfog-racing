<script lang="ts">
  import { raceStore } from "$lib/stores/race.svelte";
  import { sceneStatus } from "$lib/cast/scene-status.svelte";
  import { sceneLayout, quadSeat } from "$lib/cast/layout";
  import { resolveSlots } from "$lib/cast/params";
  import { castRace } from "$lib/cast/race.svelte";
  import { relaySeatCard, relaySeatPool } from "$lib/relay";
  import { parseDagGraph } from "$lib/dag";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastDesk from "$lib/components/cast/CastDesk.svelte";
  import CastPov from "$lib/components/cast/CastPov.svelte";
  import RunnerCard from "$lib/components/cast/RunnerCard.svelte";

  let { data } = $props();
  let params = $derived(data.castParams);
  let layout = $derived(sceneLayout("quad", { cams: params.cams }));

  // Live rows, seated in the order the URL asked for.
  let seated = $derived(
    resolveSlots(relaySeatPool(raceStore.leaderboard), params.slots),
  );
  // Which POV holes actually hold a runner right now, for CastPlate: a
  // field smaller than four should not pierce a hole nobody sits in.
  let seatedSlots = $derived(seated.flatMap((p, i) => (p ? [i + 1] : [])));
  let ranks = $derived(
    new Map(raceStore.leaderboard.map((p, i) => [p.id, i + 1])),
  );
  // "setup" until the start countdown is over: see sceneStatus.
  const shownStatus = sceneStatus(() => ({
    status: raceStore.race?.status ?? data.race.status,
    startedAt: raceStore.race?.started_at ?? data.race.started_at,
    delayMs: params.delayMs,
  }));
  let raceStatus = $derived(shownStatus.current);
  // The REST race, read again on a relay race when its teams change: the
  // avatars, and each team's first runner.
  const rest = castRace(() => data.race);
  let avatars = $derived(
    new Map(
      rest.current.participants.map((p) => [p.id, p.user.twitch_avatar_url]),
    ),
  );
  // A seated relay team's card data (`relaySeatCard`), by row id: read off
  // the seated rows alone, never the whole field.
  let teamCards = $derived(
    new Map(
      seated.flatMap((p) => {
        const card = p ? relaySeatCard(p, rest.current, raceStatus) : null;
        return card ? [[p!.id, card] as const] : [];
      }),
    ),
  );
  let totalLayers = $derived(
    raceStore.seed?.total_layers ?? data.race.seed_total_layers,
  );

  // WsParticipant.current_zone is a graph node id, never a display string
  // (see RunnerCard's zoneLabel): resolve it from the seed's own graph, the
  // same nodeNames pattern the metro scene's log builds. Label names, so a
  // boss arena reads as the boss actually fought there (DagNode.labelName).
  let zoneNames = $derived(
    new Map(
      raceStore.seed?.graph_json
        ? parseDagGraph(raceStore.seed.graph_json).nodes.map((n) => [
            n.id,
            n.labelName,
          ])
        : [],
    ),
  );
</script>

<CastPlate scene="quad" cams={params.cams} guides={params.guides} {seatedSlots}>
  {#each seated as participant, i (i)}
    {@const slot = i + 1}
    {@const hole = layout.holes.find((h) => h.id === `pov${slot}`)!}
    <CastPov
      rect={hole}
      {participant}
      {slot}
      nameplate={false}
      guides={params.guides}
    />
    {#if participant}
      <RunnerCard
        {participant}
        rank={ranks.get(participant.id) ?? slot}
        avatarUrl={teamCards.get(participant.id)?.avatarUrl ??
          avatars.get(participant.id) ??
          null}
        roster={teamCards.get(participant.id)?.roster}
        {totalLayers}
        {zoneNames}
        rect={quadSeat(slot).card}
        variant={quadSeat(slot).mirrored ? "mirror" : "card"}
        leader={ranks.get(participant.id) === 1}
        {raceStatus}
      />
    {/if}
  {/each}
  <CastDesk
    scene="quad"
    race={data.race}
    cams={params.cams}
    casters={params.casters}
    partnerName={data.partnerName}
  />
</CastPlate>
