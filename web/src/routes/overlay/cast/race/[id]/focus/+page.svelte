<script lang="ts">
  import { onMount } from "svelte";
  import { raceStore } from "$lib/stores/race.svelte";
  import { sceneStatus } from "$lib/cast/scene-status.svelte";
  import { sceneLayout } from "$lib/cast/layout";
  import { resolveSlots } from "$lib/cast/params";
  import { castRace } from "$lib/cast/race.svelte";
  import { relaySeatCard, relaySeatPool } from "$lib/relay";
  import { parseDagGraph } from "$lib/dag";
  import { buildCastSplits } from "$lib/cast/splits";
  import { formatCombo } from "$lib/weapons";
  import {
    getWeaponName,
    isCatalogueReady,
    loadCatalogue,
  } from "$lib/stores/weaponsCatalogue.svelte";
  import CastPlate from "$lib/components/cast/CastPlate.svelte";
  import CastDesk from "$lib/components/cast/CastDesk.svelte";
  import CastPov from "$lib/components/cast/CastPov.svelte";
  import RunnerCard from "$lib/components/cast/RunnerCard.svelte";
  import CastMiniStandings from "$lib/components/cast/CastMiniStandings.svelte";

  let { data } = $props();
  let params = $derived(data.castParams);
  let layout = $derived(
    sceneLayout("focus", { focus: params.focus, cams: params.cams }),
  );

  // Live rows, seated in the order the URL asked for.
  let seated = $derived(
    resolveSlots(relaySeatPool(raceStore.leaderboard), params.slots),
  );
  // Which POV/hero holes actually hold a runner right now, for CastPlate: a
  // field smaller than four should not pierce a hole nobody sits in,
  // including when the hero slot itself is empty.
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
  // same nodeNames pattern the quad scene builds and buildCastSplits reuses.
  // The hero card also reads each zone's tier off the same nodes.
  let graphNodes = $derived(
    raceStore.seed?.graph_json
      ? parseDagGraph(raceStore.seed.graph_json).nodes
      : [],
  );
  let zoneNames = $derived(new Map(graphNodes.map((n) => [n.id, n.labelName])));
  let zoneTiers = $derived(new Map(graphNodes.map((n) => [n.id, n])));

  // The hero hole is the one the geometry marked "hero"; every other hole
  // here is a small "pov". Its slot number comes out of the hole's own id
  // (`pov${n}`), the same shape every hole in this module uses.
  let heroHole = $derived(layout.holes.find((h) => h.role === "hero")!);
  let heroSlot = $derived(Number(heroHole.id.slice(3)));
  let heroParticipant = $derived(seated[heroSlot - 1]);
  let heroSplits = $derived(
    buildCastSplits(heroParticipant?.zone_history ?? null, zoneNames),
  );

  // The wielded combo resolves to names only once the catalogue is in, so
  // a card never prints the raw "Weapon #..." fallback mid-load; an OBS
  // scene stays up for hours, so a failed load retries instead of
  // silencing the line for the whole broadcast.
  let catalogueReady = $state(false);
  onMount(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const attempt = () => {
      loadCatalogue()
        .catch(() => {})
        .then(() => {
          if (isCatalogueReady()) catalogueReady = true;
          else timer = setTimeout(attempt, 30_000);
        });
    };
    attempt();
    return () => {
      if (timer) clearTimeout(timer);
    };
  });

  let heroWeapons = $derived.by(() => {
    if (!catalogueReady || !heroParticipant) return "";
    const ids = raceStore.currentWeapons[heroParticipant.id];
    return ids ? formatCombo(ids, getWeaponName) : "";
  });
</script>

<CastPlate
  scene="focus"
  focus={params.focus}
  cams={params.cams}
  guides={params.guides}
  {seatedSlots}
>
  {#each seated as participant, i (i)}
    {@const slot = i + 1}
    {@const hole = layout.holes.find((h) => h.id === `pov${slot}`)!}
    <CastPov
      rect={hole}
      {participant}
      {slot}
      nameplate={hole.role !== "hero"}
      guides={params.guides}
      holderName={participant
        ? teamCards.get(participant.id)?.runnerName
        : null}
    />
  {/each}
  {#if heroParticipant}
    <RunnerCard
      participant={heroParticipant}
      rank={ranks.get(heroParticipant.id) ?? heroSlot}
      avatarUrl={teamCards.get(heroParticipant.id)?.avatarUrl ??
        avatars.get(heroParticipant.id) ??
        null}
      roster={teamCards.get(heroParticipant.id)?.roster}
      holderName={teamCards.get(heroParticipant.id)?.runnerName}
      {totalLayers}
      {zoneNames}
      {zoneTiers}
      rect={layout.panels.focus}
      variant="tall"
      leader={ranks.get(heroParticipant.id) === 1}
      {raceStatus}
      splits={heroSplits}
      weapons={heroWeapons}
    />
  {/if}
  <CastMiniStandings
    participants={raceStore.leaderboard}
    rect={layout.panels.standings}
    {raceStatus}
  />
  <CastDesk
    scene="focus"
    race={data.race}
    cams={params.cams}
    casters={params.casters}
    partnerName={data.partnerName}
  />
</CastPlate>
